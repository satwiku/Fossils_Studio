"""Pin the code under test: copy a repo's scope at its pinned commit into
`workspace/snapshots/<KEY>/<commit>/` and register the manifest (files, sha256, batches).

    python -m scripts.snapshot_repo --repo GR
    python -m scripts.snapshot_repo --repo GR --from-folder workspace/sources/GildedRose-Refactoring-Kata

Default: clone the configured URL into `workspace/sources/<repo name>` (reused if present) and
check out the pinned commit. `--from-folder` uses a local copy: with a `.git` folder its HEAD
must equal the pinned commit; without one the manifest records `commit_verified: false`.

Copied: every `scope_paths` folder and `policy_docs` file, keeping relative paths, skipping
`__pycache__/`, `.git/` and `.DS_Store`. In-scope files: files under the scope paths whose path
relative to the scope folder matches an `include` glob (`**` = any number of folders), sorted.
Re-running is a no-op when every hash matches; any mismatch is an error.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from scripts import settings, store_manager

SKIP_DIRS = frozenset({"__pycache__", ".git"})
SKIP_FILES = frozenset({".DS_Store"})


class SnapshotError(Exception):
    """The snapshot could not be made or does not match."""


def repo_config(repo_key: str) -> dict[str, Any]:
    for r in settings.load_repos():
        if r["key"] == repo_key:
            return r
    raise SnapshotError(f"repo {repo_key} is not in config/repos.yaml")


def snapshot_dir(repo_key: str, commit: str) -> Path:
    """`workspace/snapshots/<KEY>/<commit>/`."""
    return Path(settings.WORKSPACE_DIR) / "snapshots" / repo_key / commit


def repo_name(url: str) -> str:
    name = url.rstrip("/").rsplit("/", 1)[-1]
    return name[:-4] if name.endswith(".git") else name


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """`**/` = zero or more folders, `*` = anything but `/`, `?` = one character but `/`."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(f"^{out}$")


def _walk(base: Path, rel: str) -> list[str]:
    """Copyable files under `base/rel` (a folder or one file), as sorted repo-relative POSIX paths."""
    top = base / rel
    if top.is_file():
        return [PurePosixPath(rel).as_posix()]
    if not top.is_dir():
        raise SnapshotError(f"{top} does not exist")
    files = []
    for p in top.rglob("*"):
        parts = p.relative_to(base).parts
        if p.is_file() and not (set(parts) & SKIP_DIRS) and p.name not in SKIP_FILES:
            files.append(PurePosixPath(*parts).as_posix())
    return sorted(files)


def source_tree(source: Path, cfg: Mapping[str, Any]) -> dict[str, str]:
    """{repo-relative path: sha256} of everything the snapshot copies."""
    paths: set[str] = set()
    for rel in [*cfg.get("scope_paths", []), *cfg.get("policy_docs", [])]:
        paths.update(_walk(source, rel))
    return {p: sha256_file(source / p) for p in sorted(paths)}


def scope_files(tree: Mapping[str, str], cfg: Mapping[str, Any]) -> list[dict[str, str]]:
    """In-scope files: under a scope path and matching an include glob (relative to the scope path)."""
    patterns = [glob_to_regex(p) for p in cfg.get("include", ["**/*"])]
    out = []
    for path in sorted(tree):
        for scope in cfg.get("scope_paths", []):
            prefix = PurePosixPath(scope).as_posix().rstrip("/") + "/"
            if path.startswith(prefix) and any(rx.match(path[len(prefix):]) for rx in patterns):
                out.append({"path": path, "sha256": tree[path]})
                break
    return out


def make_batches(files: list[Mapping[str, str]], batch_size: int) -> list[dict[str, Any]]:
    if batch_size < 1:
        raise SnapshotError(f"batch_size must be at least 1, got {batch_size}")
    paths = [f["path"] for f in files]
    return [{"batch": i // batch_size + 1, "files": paths[i:i + batch_size]}
            for i in range(0, len(paths), batch_size)]


def _git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise SnapshotError(f"git {' '.join(args)} failed in {cwd}: {r.stderr.strip()}")
    return r.stdout.strip()


def _verify_git_checkout(folder: Path, cfg: Mapping[str, Any]) -> None:
    head = _git(folder, "rev-parse", "HEAD")
    if head != cfg["commit"]:
        raise SnapshotError(f"{folder} is at {head}, but {cfg['key']} is pinned to {cfg['commit']}. "
                            f"Run: git -C {folder} checkout {cfg['commit']}")
    paths = [*cfg.get("scope_paths", []), *cfg.get("policy_docs", [])]
    dirty = _git(folder, "status", "--porcelain", "--untracked-files=no", "--", *paths)
    if dirty:
        raise SnapshotError(f"{folder} has local changes in the snapshot scope:\n{dirty}")


def prepare_source(cfg: Mapping[str, Any], from_folder: str | Path | None) -> tuple[Path, bool]:
    """Return (source folder, commit_verified)."""
    if from_folder is not None:
        folder = Path(from_folder).expanduser()
        if not folder.is_absolute():
            folder = settings.REPO_ROOT / folder
        if not folder.is_dir():
            raise SnapshotError(f"--from-folder {folder} does not exist")
        if (folder / ".git").exists():
            _verify_git_checkout(folder, cfg)
            return folder, True
        return folder, False
    folder = Path(settings.WORKSPACE_DIR) / "sources" / repo_name(cfg["url"])
    if not (folder / ".git").exists():
        folder.parent.mkdir(parents=True, exist_ok=True)
        _git(folder.parent, "clone", "--quiet", cfg["url"], folder.name)  # the only network call
    if _git(folder, "rev-parse", "HEAD") != cfg["commit"]:
        _git(folder, "checkout", "--quiet", "--detach", cfg["commit"])
    _verify_git_checkout(folder, cfg)
    return folder, True


def snapshot(cfg: Mapping[str, Any], from_folder: str | Path | None = None, user: str = "system",
             role: str = "runner") -> dict[str, Any]:
    """Make (or check) the snapshot and register the manifest. Returns the manifest and
    `changed` (False when everything already matched and nothing was written)."""
    key, commit = cfg["key"], cfg["commit"]
    if not re.fullmatch(r"[0-9a-f]{40}", commit or ""):
        raise SnapshotError(f"{key}: commit must be a full 40-hex SHA, got {commit!r}")
    source, verified = prepare_source(cfg, from_folder)
    tree = source_tree(source, cfg)
    dest = snapshot_dir(key, commit)

    changed = False
    if dest.exists():
        existing = source_tree(dest, cfg)
        if existing != tree:
            diff = sorted(set(existing.items()) ^ set(tree.items()))
            raise SnapshotError(f"{dest} does not match the source ({len(diff)} differing entries, e.g. "
                                f"{[p for p, _ in diff[:3]]}). Delete the snapshot folder to rebuild it.")
    else:
        tmp = dest.with_name(dest.name + ".partial")
        if tmp.exists():
            shutil.rmtree(tmp)
        for rel in tree:
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / rel, tmp / rel)
        if source_tree(tmp, cfg) != tree:
            shutil.rmtree(tmp)
            raise SnapshotError("copied files do not hash the same as the source")
        tmp.rename(dest)
        changed = True

    files = scope_files(tree, cfg)
    if not files:
        raise SnapshotError(f"{key}: no files match include {cfg.get('include')} "
                            f"under {cfg.get('scope_paths')}")
    batches = make_batches(files, int(cfg.get("batch_size", 5)))
    store_manager.init_store()
    try:
        old = store_manager.get_manifest(key)
    except store_manager.StoreError:
        old = {}
    if old.get("files") and old.get("commit") == commit and old["files"] != files:
        raise SnapshotError(f"{key}: file hashes differ from the registered manifest for commit {commit}")
    snap_rel = dest.relative_to(settings.REPO_ROOT).as_posix() if dest.is_relative_to(settings.REPO_ROOT) \
        else str(dest)
    wanted = {"files": files, "batches": batches, "commit": commit, "commit_verified": verified,
              "snapshot": snap_rel}
    if old and all(old.get(k) == v for k, v in wanted.items()):
        return {**old, "changed": changed}
    manifest = store_manager.register_repo({**cfg, **wanted, "snapshot_at": datetime.now(UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ")}, user=user, role=role)
    return {**manifest, "changed": True}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.snapshot_repo",
                                     description="Snapshot a configured repo at its pinned commit.")
    parser.add_argument("--repo", required=True, help="repo key from config/repos.yaml, e.g. GR")
    parser.add_argument("--from-folder", help="use this local copy instead of cloning")
    args = parser.parse_args(argv)
    try:
        m = snapshot(repo_config(args.repo), args.from_folder)
    except (SnapshotError, store_manager.StoreError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"{'Snapshot registered' if m['changed'] else 'Snapshot unchanged'}: {m['snapshot']}")
    print(f"commit {m['commit']} (verified: {str(m['commit_verified']).lower()})")
    for b in m["batches"]:
        print(f"batch {b['batch']}: {', '.join(b['files'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
