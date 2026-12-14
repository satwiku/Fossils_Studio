"""The Store: the single source of truth for Rule Cards, reviews and runs.

This module is the ONLY writer to `STORE_DIR` (CLAUDE.md rule 2). The Store is its own git
repository. Every write:
- takes the portable lock `store/.lock` (O_CREAT | O_EXCL, retried for up to 10 s),
- writes files atomically (`jsonio`: temp file + rename),
- and, for card, review and run-status writes, makes exactly ONE git commit with the message
  `"<op> <ids|run> by <user>:<role>"`.
`save_run_artifact` writes without committing; its files ride along in the next `save_drafts`
or `finish_run` commit of that run.

Layout (ARCHITECTURE §10):
    repos/<KEY>/manifest.json         cards/<KEY>/<KEY>-R001.json      reviews/<KEY>.jsonl
    runs/<KEY>/<run_id>/...           generated/<KEY>/{rules.md, coverage.md, graph.json, search.sqlite}
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from scripts import jsonio, settings
from scripts.notation import NotationError, render
from scripts.schema_tools import card_statuses, review_tags, validate_card

LOCK_TIMEOUT = 10.0  # seconds
LOCK_POLL = 0.05
GIT_USER = "fossils-studio"
GIT_EMAIL = "fossils-studio@localhost"
SYSTEM = "system"

FROZEN = ("approved", "approved_with_edits")
RUN_FINAL = ("completed", "completed_with_failures", "failed", "incomplete")
MODES = ("normal", "stability")
LAYOUT_DIRS = ("cards", "generated", "repos", "reviews", "runs")

KEY_RE = re.compile(r"^[A-Z]{2,6}$")
CARD_ID_RE = re.compile(r"^([A-Z]{2,6})-R([0-9]{3})$")
RUN_ID_RE = re.compile(r"^([A-Z]{2,6})-run-([0-9]{3,})$")
DRAFT_REF_RE = re.compile(r"^d([0-9]{1,3})$")
CANDIDATE_RE = re.compile(r"^(.+):(.+):([0-9]+)$")
REDRAFT_RE = re.compile(r"redraft_of:\s*([A-Z]{2,6}-R[0-9]{3})")

# Fields only scripts write; an SME edit never changes them (CLAUDE.md rule 4).
SYSTEM_FIELDS = ("schema_version", "id", "version", "status", "binding_key", "history",
                 "provenance", "evidence", "review")
SYSTEM_SOURCE_FIELDS = ("repo_key", "commit", "language")
MAJOR_FIELDS = ("logic", "inputs", "outputs")

# action -> (allowed from-statuses, to-status). ARCHITECTURE §6 and DECISIONS D3.
TRANSITIONS: dict[str, tuple[frozenset[str], str]] = {
    "approve": (frozenset({"in_review"}), "approved"),
    "approve_with_edits": (frozenset({"in_review", "approved", "approved_with_edits"}),
                           "approved_with_edits"),
    "reject": (frozenset({"in_review"}), "rejected"),
}


class StoreError(Exception):
    """A Store operation was refused or failed."""


class StoreLocked(StoreError):
    """Another writer holds store/.lock."""


class InvalidTransition(StoreError):
    """The requested status change is not in the transition table."""


# ── paths and small helpers ────────────────────────────────────────────────────────────


def store_root() -> Path:
    return Path(settings.STORE_DIR)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rel(p: Path) -> str:
    return p.relative_to(store_root()).as_posix()


def manifest_path(repo_key: str) -> Path:
    return store_root() / "repos" / repo_key / "manifest.json"


def card_path(card_id: str) -> Path:
    return store_root() / "cards" / _card_repo(card_id) / f"{card_id}.json"


def reviews_path(repo_key: str) -> Path:
    return store_root() / "reviews" / f"{repo_key}.jsonl"


def run_dir(run_id: str) -> Path:
    key, _ = _parse_run_id(run_id)
    return store_root() / "runs" / key / run_id


def generated_dir(repo_key: str) -> Path:
    return store_root() / "generated" / repo_key


def _check_key(repo_key: str) -> str:
    if not isinstance(repo_key, str) or not KEY_RE.match(repo_key):
        raise StoreError(f"repo key must be 2–6 upper-case letters, got {repo_key!r}")
    return repo_key


def _card_repo(card_id: str) -> str:
    m = CARD_ID_RE.match(card_id or "")
    if not m:
        raise StoreError(f"not a rule ID: {card_id!r}")
    return m.group(1)


def _parse_run_id(run_id: str) -> tuple[str, int]:
    m = RUN_ID_RE.match(run_id or "")
    if not m:
        raise StoreError(f"not a run ID: {run_id!r}")
    return m.group(1), int(m.group(2))


def _ref_num(ref: str) -> int:
    m = DRAFT_REF_RE.match(ref or "")
    if not m:
        raise StoreError(f"not a draft_ref: {ref!r}")
    return int(m.group(1))


def candidate_path(candidate_id: str) -> str:
    m = CANDIDATE_RE.match(candidate_id or "")
    if not m:
        raise StoreError(f"not a candidate ID (path:symbol:line): {candidate_id!r}")
    return m.group(1)


def coverage_hash(card: Mapping[str, Any]) -> str:
    """First 8 hex of sha256 over the covered candidates' line offsets from `source.lines.start`:
    sorted, de-duplicated, written as decimal integers joined by `,` (e.g. `"0,3,5"`)."""
    start = ((card.get("source") or {}).get("lines") or {}).get("start")
    if not isinstance(start, int):
        raise StoreError(f"card {card.get('draft_ref') or card.get('id')}: source.lines.start is needed")
    offsets: set[int] = set()
    for cid in card.get("covers_candidates", []):
        m = CANDIDATE_RE.match(cid or "")
        if not m:
            raise StoreError(f"not a candidate ID (path:symbol:line): {cid!r}")
        offsets.add(int(m.group(3)) - start)
    return hashlib.sha256(",".join(str(o) for o in sorted(offsets)).encode()).hexdigest()[:8]


def binding_key(card: Mapping[str, Any]) -> str:
    """`<path>::<symbol>::<first 12 hex of span_hash>::<coverage_hash>` (DECISIONS D14, amended).

    The last part tells apart different rules written over the same lines."""
    src = card.get("source") or {}
    span = src.get("span_hash") or ""
    if not (src.get("path") and src.get("symbol") and span.startswith("sha256:") and len(span) == 71):
        raise StoreError(f"card {card.get('draft_ref') or card.get('id')}: source.path, source.symbol and "
                         "source.span_hash (sha256:<64 hex>) are needed for a binding key")
    return f"{src['path']}::{src['symbol']}::{span[7:19]}::{coverage_hash(card)}"


def evidence_state(evidence: Mapping[str, Any] | None) -> str:
    """`passed`, `failed` or `not_run`. Only `passed is True` counts as passed; `passed: null`
    (a check that was not run, e.g. demo cards) never does. Use this everywhere a pass is counted."""
    if not evidence:
        return "failed"
    if evidence.get("passed") is True:
        return "passed"
    if evidence.get("passed") is None and "passed" in evidence:
        return "not_run"
    return "failed"


def evidence_passed(card: Mapping[str, Any]) -> bool:
    """True only when the card's last evidence check ran and passed."""
    return evidence_state(card.get("evidence")) == "passed"


# ── lock and git ───────────────────────────────────────────────────────────────────────

_lock_state = threading.local()


@contextlib.contextmanager
def _locked() -> Iterator[None]:
    """Hold store/.lock. Re-entrant within one thread."""
    if getattr(_lock_state, "depth", 0):
        _lock_state.depth += 1
        try:
            yield
        finally:
            _lock_state.depth -= 1
        return
    _require_store()
    lock = store_root() / ".lock"
    deadline = time.monotonic() + LOCK_TIMEOUT
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise StoreLocked(f"{lock} is held by another writer (waited {LOCK_TIMEOUT:g} s). "
                                  "If no other Rules Hub process is running, delete that file.") from None
            time.sleep(LOCK_POLL)
    try:
        os.write(fd, f"{os.getpid()}\n".encode())
        os.close(fd)
        _lock_state.depth = 1
        yield
    finally:
        _lock_state.depth = 0
        lock.unlink(missing_ok=True)


def _git(*args: str, check: bool = True) -> str:
    cmd = ["git", "-c", f"user.name={GIT_USER}", "-c", f"user.email={GIT_EMAIL}",
           "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args]
    r = subprocess.run(cmd, cwd=store_root(), capture_output=True, text=True)
    if check and r.returncode != 0:
        raise StoreError(f"git {' '.join(args)} failed: {r.stderr.strip() or r.stdout.strip()}")
    return r.stdout


def _commit(op: str, subject: str, user: str, role: str, paths: Iterable[Path]) -> str:
    """Stage `paths` (files or folders) and make exactly one commit. Returns the commit hash."""
    rels = sorted({_rel(p) for p in paths if p.exists()})
    if rels:  # OS clutter (.DS_Store) is never staged, whatever the Store's .gitignore says
        _git("add", "-A", "--", *rels, ":(exclude,glob)**/.DS_Store")
    _git("commit", "-q", "--allow-empty", "-m", f"{op} {subject} by {user}:{role}")
    return _git("rev-parse", "HEAD").strip()


def _require_store() -> None:
    if not (store_root() / ".git").is_dir():
        raise StoreError(f"no Store at {store_root()}: run `python -m scripts.store_manager init` first")


def init_store() -> Path:
    """Create the Store (a git repo with the §10 layout). A no-op when it already exists."""
    root = store_root()
    if (root / ".git").is_dir():
        return root
    root.mkdir(parents=True, exist_ok=True)
    _git("init", "-q", "-b", "main")
    _git("config", "user.name", GIT_USER)
    _git("config", "user.email", GIT_EMAIL)
    jsonio.write_text_atomic(".lock\n.*.tmp\n.DS_Store\n", root / ".gitignore")
    for d in LAYOUT_DIRS:
        (root / d).mkdir(exist_ok=True)
        jsonio.write_text_atomic("", root / d / ".gitkeep")
    with _locked():
        _commit("init", "store", SYSTEM, SYSTEM, [root / ".gitignore", *(root / d for d in LAYOUT_DIRS)])
    return root


# ── repos ──────────────────────────────────────────────────────────────────────────────


def get_manifest(repo_key: str) -> dict[str, Any]:
    p = manifest_path(_check_key(repo_key))
    if not p.exists():
        raise StoreError(f"repo {repo_key} is not registered")
    return jsonio.load(p)


def list_repos() -> list[dict[str, Any]]:
    return [jsonio.load(p) for p in sorted((store_root() / "repos").glob("*/manifest.json"))]


def register_repo(cfg: Mapping[str, Any], user: str = SYSTEM, role: str = "runner") -> dict[str, Any]:
    """Create or update `repos/<KEY>/manifest.json` from a repos.yaml entry.

    `answer_key` is never copied into the Store (CLAUDE.md rule 5). `next_rule_number` and
    `registered_at` survive re-registration; `files` and `batches` are kept unless given.
    """
    key = _check_key(cfg.get("key", ""))
    with _locked():
        p = manifest_path(key)
        old = jsonio.load(p) if p.exists() else {}
        manifest = {k: copy.deepcopy(v) for k, v in cfg.items() if k != "answer_key"}
        manifest["files"] = copy.deepcopy(cfg.get("files", old.get("files", [])))
        manifest["batches"] = copy.deepcopy(cfg.get("batches", old.get("batches", [])))
        manifest["next_rule_number"] = old.get("next_rule_number", 1)
        manifest["registered_at"] = old.get("registered_at", _now())
        manifest["updated_at"] = _now()
        jsonio.dump(manifest, p)
        _commit("register_repo", key, user, role, [p])
    return manifest


# ── runs ───────────────────────────────────────────────────────────────────────────────


def get_run(run_id: str) -> dict[str, Any]:
    p = run_dir(run_id) / "run.json"
    if not p.exists():
        raise StoreError(f"run {run_id} does not exist")
    return jsonio.load(p)


def list_runs(repo_key: str) -> list[dict[str, Any]]:
    base = store_root() / "runs" / _check_key(repo_key)
    runs = [jsonio.load(p) for p in base.glob("*/run.json")]
    return sorted(runs, key=lambda r: _parse_run_id(r["run_id"])[1])


def start_run(repo_key: str, batch: int, mode: str = "normal", user: str = SYSTEM,
              role: str = "runner") -> str:
    """Create `runs/<KEY>/<KEY>-run-<NNN>/run.json` (status `running`). Returns the run ID."""
    if mode not in MODES:
        raise StoreError(f"mode must be one of {MODES}, got {mode!r}")
    manifest = get_manifest(repo_key)
    with _locked():
        base = store_root() / "runs" / repo_key
        numbers = [_parse_run_id(p.name)[1] for p in base.glob(f"{repo_key}-run-*")
                   if RUN_ID_RE.match(p.name)]
        run_id = f"{repo_key}-run-{max(numbers, default=0) + 1:03d}"
        run = {"run_id": run_id, "repo_key": repo_key, "batch": batch, "mode": mode, "status": "running",
               "commit": manifest.get("commit"), "started_at": _now(), "finished_at": None,
               "started_by": f"{user}:{role}", "counts": {}, "stages": []}
        jsonio.dump(run, base / run_id / "run.json")
        _commit("start_run", run_id, user, role, [base / run_id])
    return run_id


def _check_artifact_path(relpath: str) -> PurePosixPath:
    rel = PurePosixPath(relpath)
    if not rel.parts or rel.is_absolute() or ".." in rel.parts or "\\" in relpath:
        raise StoreError(f"artifact path must be relative and inside the run folder: {relpath!r}")
    if rel.as_posix() == "run.json":
        raise StoreError("run.json is written only by start_run / finish_run")
    return rel


def save_run_artifact(run_id: str, relpath: str, obj: Any) -> Path:
    """Write a JSON artifact under the run folder WITHOUT committing (DECISIONS D7)."""
    rel = _check_artifact_path(relpath)
    get_run(run_id)
    with _locked():
        return jsonio.dump(obj, run_dir(run_id) / rel)


def finish_run(run_id: str, status: str, counts: Mapping[str, Any] | None = None, user: str = SYSTEM,
               role: str = "runner") -> dict[str, Any]:
    """Close a run. Commits run.json together with any artifacts not yet committed."""
    if status not in RUN_FINAL:
        raise StoreError(f"final run status must be one of {RUN_FINAL}, got {status!r}")
    with _locked():
        run = get_run(run_id)
        if run["status"] in RUN_FINAL:
            raise StoreError(f"run {run_id} is already {run['status']}")
        run["status"] = status
        run["finished_at"] = _now()
        run["counts"] = {**run.get("counts", {}), **dict(counts or {})}
        jsonio.dump(run, run_dir(run_id) / "run.json")
        _commit("finish_run", f"{run_id} {status}", user, role, [run_dir(run_id)])
    return run


EVALUATION_NAME_RE = re.compile(r"^(metrics|compare-[A-Z]{2,6}-run-[0-9]{3,})\.json$")


def save_evaluation(run_id: str, name: str, obj: Any, user: str = SYSTEM, role: str = "runner") -> Path:
    """Write `metrics.json` or `compare-<run>.json` into a run folder (DECISIONS D41). On an open
    run (step 11 of build_run) it is not committed and rides in the finish_run commit; on a
    finished run it makes one commit `evaluate_run <run> <name>`."""
    if not EVALUATION_NAME_RE.match(name):
        raise StoreError(f"evaluation file must be metrics.json or compare-<run_id>.json, got {name!r}")
    with _locked():
        run = get_run(run_id)
        target = jsonio.dump(obj, run_dir(run_id) / name)
        if run["status"] in RUN_FINAL:
            _commit("evaluate_run", f"{run_id} {name}", user, role, [target])
    return target


RUN_OPEN = ("running", "waiting_for_handoff")
_RUN_FIXED = ("run_id", "repo_key", "batch", "mode", "commit", "started_at", "started_by", "finished_at")


def update_run(run_id: str, changes: Mapping[str, Any], commit_op: str | None = None, user: str = SYSTEM,
               role: str = "runner") -> dict[str, Any]:
    """Update an open run's progress fields in run.json (DECISIONS D35). No commit, unless
    `commit_op` is given (e.g. `pause_run` when waiting for a handoff): then one commit that also
    carries the run's pending artifacts. Identity fields can't change; status stays open."""
    fixed = sorted(set(changes) & set(_RUN_FIXED))
    if fixed:
        raise StoreError(f"run fields {fixed} can't be changed with update_run")
    if "status" in changes and changes["status"] not in RUN_OPEN:
        raise StoreError(f"update_run status must be one of {RUN_OPEN}; use finish_run to close a run")
    with _locked():
        run = get_run(run_id)
        if run["status"] in RUN_FINAL:
            raise StoreError(f"run {run_id} is already {run['status']}")
        run.update(copy.deepcopy(dict(changes)))
        jsonio.dump(run, run_dir(run_id) / "run.json")
        if commit_op:
            _commit(commit_op, f"{run_id} {run['status']}", user, role, [run_dir(run_id)])
    return run


# ── cards ──────────────────────────────────────────────────────────────────────────────


def get_card(card_id: str) -> dict[str, Any]:
    p = card_path(card_id)
    if not p.exists():
        raise StoreError(f"card {card_id} does not exist")
    return jsonio.load(p)


def list_cards(repo_key: str, status: str | None = None, type: str | None = None) -> list[dict[str, Any]]:
    """Cards of one repo, sorted by ID, optionally filtered by status and type."""
    base = store_root() / "cards" / _check_key(repo_key)
    cards = [jsonio.load(p) for p in sorted(base.glob(f"{repo_key}-R*.json"))]
    return [c for c in cards
            if (status is None or c.get("status") == status) and (type is None or c.get("type") == type)]


def review_queue(repo_key: str) -> list[dict[str, Any]]:
    """Cards waiting for an SME (`in_review`), grouped by file (sorted by path, then ID). Each
    entry carries `evidence_state`; a card whose check was not run is labelled `not_run`,
    never `passed`."""
    queue = [{**c, "evidence_state": evidence_state(c.get("evidence"))}
             for c in list_cards(repo_key, status="in_review")]
    return sorted(queue, key=lambda c: ((c.get("source") or {}).get("path", ""), c["id"]))


def _evidence_summary(run_id: str, ev: Mapping[str, Any] | None) -> dict[str, Any]:
    if not ev:
        return {"passed": False, "run_id": run_id, "note": "no evidence result was given"}
    state = evidence_state(ev)
    out: dict[str, Any] = {"passed": None if state == "not_run" else state == "passed", "run_id": run_id}
    for k in ("cases_checked", "note", "reason", "demo"):
        if k in ev:
            out[k] = ev[k]
    gates = ev.get("gates") or {}
    if gates:
        out["gates"] = {g: bool(r.get("passed")) if isinstance(r, Mapping) else bool(r)
                        for g, r in sorted(gates.items())}
        e7 = gates.get("E7")
        if isinstance(e7, Mapping) and e7.get("messages"):
            out["e7_messages"] = list(e7["messages"])
    return out


def _match_existing(draft: Mapping[str, Any], bkey: str, repo_key: str, existing: Mapping[str, dict],
                    by_binding: Mapping[str, list[str]], claimed: set[str]) -> str | None:
    """Reuse an ID: same binding key first (ties: same type, then same name, then lowest ID),
    then `redraft_of: <id>` in notes. Each existing ID is claimed at most once per save."""
    free = [i for i in by_binding.get(bkey, []) if i not in claimed]
    if free:
        free.sort(key=lambda i: (existing[i].get("type") != draft.get("type"),
                                 existing[i].get("name") != draft.get("name"), i))
        return free[0]
    m = REDRAFT_RE.search(draft.get("notes") or "")
    if m and m.group(1) in existing and m.group(1) not in claimed and _card_repo(m.group(1)) == repo_key:
        return m.group(1)
    return None


IdentityFn = Callable[[Mapping[str, Mapping[str, Any]], Mapping[str, Mapping[str, Any]],
                       Mapping[str, Mapping[str, Any]]], Mapping[str, Mapping[str, Any]]]


def save_drafts(run_id: str, path: str, cards: list[Mapping[str, Any]], dispositions: list[Mapping[str, Any]],
                evidence: Mapping[str, Mapping[str, Any]], user: str = SYSTEM,
                role: str = "runner", identity: IdentityFn | None = None) -> dict[str, str]:
    """Save one file's checked drafts. Returns {draft_ref: id} (stability runs: unmatched
    drafts map to their draft_ref).

    - IDs (DECISIONS D48), in this order: (1) the same binding key, or `redraft_of: <id>`;
      (2) `identity(drafts, candidates, existing)` for the drafts still unmatched, where
      candidates are the existing cards not yet claimed and not frozen; it returns
      {draft_ref: {"to": id, "agreement": float, "cases": int}} (build_run passes the behaviour
      match: same path, symbol and output names, agreement ≥ 0.99 on the adapter's input grid);
      (3) the next `<KEY>-R<NNN>`. Each existing ID is claimed at most once. The way each draft
      was matched is recorded in its history entry (`identity`).
    - `depends_on` draft refs are rewritten to IDs; version `0.<run>.0`; status `in_review`
      when evidence passed, else `evidence_failed`.
    - A card that is `approved` / `approved_with_edits` is never overwritten.
    - mode `stability`: nothing is written to `cards/` and no ID is consumed; drafts go to
      `runs/<KEY>/<run>/cards/<path>/<draft_ref>.json`.
    - Dispositions go to the run's `dispositions.json` under `path`; full evidence results to
      `evidence/<id>.json`. One commit, which also carries the run's pending artifacts.
    """
    run = get_run(run_id)
    key, run_no = _parse_run_id(run_id)
    if run["status"] in RUN_FINAL:
        raise StoreError(f"run {run_id} is already {run['status']}")
    stability = run["mode"] == "stability"
    refs = [c.get("draft_ref") for c in cards]
    if len(set(refs)) != len(refs):
        raise StoreError(f"duplicate draft_ref in {path}: {refs}")
    drafts = sorted(cards, key=lambda c: _ref_num(c.get("draft_ref", "")))
    for d in drafts:
        if (d.get("source") or {}).get("path") != path:
            raise StoreError(f"{d['draft_ref']}: source.path must be {path!r}")

    with _locked():
        manifest = get_manifest(key)
        existing = {c["id"]: c for c in list_cards(key)}
        by_binding: dict[str, list[str]] = defaultdict(list)
        for cid, c in existing.items():
            if c.get("binding_key"):
                by_binding[c["binding_key"]].append(cid)

        mapping: dict[str, str] = {}
        bkeys: dict[str, str] = {}
        how: dict[str, dict[str, Any]] = {}
        claimed: set[str] = set()
        next_no = int(manifest.get("next_rule_number", 1))
        for d in drafts:  # D48 step 1: binding key (or an explicit redraft_of)
            ref = d["draft_ref"]
            bkeys[ref] = binding_key(d)
            cid = _match_existing(d, bkeys[ref], key, existing, by_binding, claimed)
            if cid:
                claimed.add(cid)
                mapping[ref] = cid
                how[ref] = {"matched_by": "binding_key" if existing[cid].get("binding_key") == bkeys[ref]
                            else "redraft_of"}
        unmatched = {d["draft_ref"]: d for d in drafts if d["draft_ref"] not in mapping}
        candidates = {cid: c for cid, c in existing.items()
                      if cid not in claimed and c.get("status") not in FROZEN}
        if identity and unmatched and candidates:  # D48 step 2: behaviour
            for ref, m in sorted(identity(unmatched, candidates, existing).items()):
                cid = m["to"]
                if ref not in unmatched or cid not in candidates or cid in claimed:
                    raise StoreError(f"identity match {ref} -> {cid} is not allowed")
                claimed.add(cid)
                mapping[ref] = cid
                how[ref] = {"matched_by": "behaviour", "agreement": m["agreement"], "cases": m["cases"],
                            "previous_binding_key": existing[cid].get("binding_key")}
        for d in drafts:  # D48 step 3: a new card
            ref = d["draft_ref"]
            if ref in mapping:
                continue
            how[ref] = {"matched_by": "new"}
            if stability:
                mapping[ref] = ref
                continue
            if next_no > 999:
                raise StoreError(f"{key}: rule numbers are exhausted (R999)")
            mapping[ref] = f"{key}-R{next_no:03d}"
            next_no += 1

        now, version = _now(), f"0.{run_no}.0"
        to_write: list[tuple[Path, dict]] = []
        skipped: list[str] = []
        for d in drafts:
            ref = d["draft_ref"]
            cid = mapping[ref]
            prev = existing.get(cid)
            if prev and prev.get("status") in FROZEN and not stability:
                skipped.append(cid)  # frozen: never overwritten
                continue
            card = copy.deepcopy(dict(d))
            if CARD_ID_RE.match(cid):
                card.pop("draft_ref", None)
                card["id"] = cid
            card["binding_key"] = bkeys[ref]
            card["depends_on"] = [mapping.get(x, x) for x in card.get("depends_on", [])]
            card["version"] = version
            ev = evidence.get(ref)
            state = evidence_state(ev)
            if state == "not_run" and not manifest.get("demo"):
                raise StoreError(f"{ref}: the evidence check was not run; "
                                 "only a demo repo may save such cards")
            passed = state == "passed"
            card["status"] = "evidence_failed" if state == "failed" else "in_review"
            card["evidence"] = _evidence_summary(run_id, ev)
            card["provenance"] = {**card.get("provenance", {}), "run_id": run_id}
            card.pop("review", None)
            history = list(prev.get("history", [])) if prev and not stability else []
            history.append({"at": now, "event": "drafted", "run_id": run_id, "draft_ref": ref,
                            "version": version, "status": card["status"], "binding_key": bkeys[ref],
                            "identity": how[ref]})
            card["history"] = history
            if passed:
                errs = validate_card(card)
                if errs:
                    raise StoreError(f"{ref}: evidence passed but the stored card fails the schema: "
                                     f"{errs[:3]}")
            if stability:
                target = run_dir(run_id) / "cards" / path / f"{ref}.json"
            else:
                target = card_path(cid)
            to_write.append((target, card))

        rdir = run_dir(run_id)
        for target, card in to_write:
            jsonio.dump(card, target)
        for ref, ev in sorted(evidence.items()):
            if ev is not None and ref in mapping:
                jsonio.dump(dict(ev), rdir / "evidence" / f"{mapping[ref]}.json")
        disp_path = rdir / "dispositions.json"
        all_disp = jsonio.load(disp_path) if disp_path.exists() else {}
        rows = []
        for disp in dispositions:
            row = dict(disp)
            if row.get("decision") == "rule" and row.get("card_ref") in mapping:
                row["card_id"] = mapping[row["card_ref"]]
            rows.append(row)
        all_disp[path] = sorted(rows, key=lambda r: (_cand_sort(r.get("candidate_id", "")),
                                                     r.get("decision", "")))
        jsonio.dump(all_disp, disp_path)
        paths: list[Path] = [rdir]
        if not stability:
            if next_no != int(manifest.get("next_rule_number", 1)):
                manifest["next_rule_number"] = next_no
                jsonio.dump(manifest, manifest_path(key))
            paths += [store_root() / "cards" / key, manifest_path(key)]
        saved_ids = sorted(mapping[d["draft_ref"]] for d in drafts if mapping[d["draft_ref"]] not in skipped)
        subject = f"{','.join(saved_ids) or '-'} ({run_id} {path})"
        if skipped:
            subject += f" frozen-skipped:{','.join(sorted(skipped))}"
        _commit("save_drafts", subject, user, role, paths)
    return mapping


def _cand_sort(candidate_id: str) -> tuple[str, str, int]:
    m = CANDIDATE_RE.match(candidate_id)
    return (m.group(1), m.group(2), int(m.group(3))) if m else (candidate_id, "", 0)


# ── reviews ────────────────────────────────────────────────────────────────────────────


def load_reviews(repo_key: str) -> list[dict[str, Any]]:
    p = reviews_path(_check_key(repo_key))
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def _append_review(repo_key: str, event: Mapping[str, Any]) -> Path:
    p = reviews_path(repo_key)
    old = p.read_text(encoding="utf-8") if p.exists() else ""
    return jsonio.write_text_atomic(old + jsonio.dumps_line(event), p)


def _bump(version: str, previous: Mapping[str, Any], new: Mapping[str, Any]) -> str:
    major, minor, _ = (int(x) for x in version.split("."))
    if any(previous.get(f) != new.get(f) for f in MAJOR_FIELDS):
        return f"{major + 1}.0.0"
    ignore = set(SYSTEM_FIELDS)
    before = {k: v for k, v in previous.items() if k not in ignore}
    if before != {k: v for k, v in new.items() if k not in ignore}:
        return f"{major}.{minor + 1}.0"
    raise StoreError("approve_with_edits on an approved card needs at least one edit")


def _apply_edits(card: Mapping[str, Any], edited: Mapping[str, Any]) -> dict[str, Any]:
    """The SME's edited card, with every system field taken from the stored card."""
    new = copy.deepcopy(dict(edited))
    new.pop("draft_ref", None)
    for f in SYSTEM_FIELDS:
        if f in card:
            new[f] = copy.deepcopy(card[f])
        else:
            new.pop(f, None)
    old_src, new_src = card.get("source") or {}, dict(new.get("source") or {})
    for f in SYSTEM_SOURCE_FIELDS:
        if f in old_src:
            new_src[f] = old_src[f]
    moved = any(new_src.get(f) != old_src.get(f) for f in ("path", "symbol", "lines"))
    if moved and new_src.get("span_hash") == old_src.get("span_hash"):
        raise StoreError("the edit moves source.path/symbol/lines: "
                         "the caller must recompute source.span_hash")
    new_src.setdefault("span_hash", old_src.get("span_hash"))
    new["source"] = new_src
    new["binding_key"] = binding_key(new)
    return new


def record_review(card_id: str, user: str, action: str, tags: Iterable[str] | None = None, notes: str = "",
                  edited_card: Mapping[str, Any] | None = None,
                  evidence: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Apply an SME decision (approve / approve_with_edits / reject) to one card.

    `approve_with_edits` needs `edited_card` (must pass the schema) and the `evidence` result
    of checking it (must have passed). Versions: first approval `1.0.0`; a later edit bumps
    major for logic/inputs/outputs, minor otherwise. The previous version goes into `history`.
    """
    if action not in TRANSITIONS:
        raise StoreError(f"unknown review action {action!r}; use one of {sorted(TRANSITIONS)}")
    tags = list(tags or [])
    unknown = sorted(set(tags) - set(review_tags()))
    if unknown:
        raise StoreError(f"unknown tag(s) {unknown}; allowed: {review_tags()}")
    if action == "reject" and not tags:
        raise StoreError("reject needs at least one tag")
    allowed, to_status = TRANSITIONS[action]
    key = _card_repo(card_id)
    with _locked():
        card = get_card(card_id)
        if card.get("status") not in allowed:
            raise InvalidTransition(f"{card_id}: {card.get('status')} → {to_status} ({action}) "
                                    "is not allowed")
        previous = {k: v for k, v in card.items() if k != "history"}
        if action == "approve_with_edits":
            if edited_card is None:
                raise StoreError("approve_with_edits needs the edited card")
            if evidence_state(evidence) != "passed":
                raise StoreError("approve_with_edits: the edited card must pass the evidence check first")
            new = _apply_edits(card, edited_card)
        else:
            new = copy.deepcopy(card)
        old_version = card.get("version", "0.0.0")
        if action == "reject":
            version = old_version
        elif int(old_version.split(".")[0]) == 0:
            version = "1.0.0"
        else:
            version = _bump(old_version, previous, new)
        now = _now()
        new["status"] = to_status
        new["version"] = version
        new["review"] = {"by": user, "role": "sme", "at": now, "action": action, "tags": tags, "notes": notes}
        if action == "approve_with_edits":
            new["evidence"] = {**_evidence_summary((card.get("evidence") or {}).get("run_id", ""), evidence),
                               "checked_at": now, "source": "sme_edit"}
        entry: dict[str, Any] = {"at": now, "event": "review", "action": action, "by": user, "role": "sme",
                                 "tags": tags, "notes": notes, "from_status": card.get("status"),
                                 "to_status": to_status, "from_version": old_version, "to_version": version}
        if action == "approve_with_edits":
            entry["previous"] = previous
        new["history"] = list(card.get("history", [])) + [entry]
        errs = validate_card(new)
        if errs:
            raise StoreError(f"{card_id}: reviewed card fails the schema: {errs[:3]}")
        jsonio.dump(new, card_path(card_id))
        _append_review(key, {"at": now, "user": user, "role": "sme", "card_id": card_id, "version": version,
                             "action": action, "tags": tags, "notes": notes})
        _commit(f"record_review:{action}", card_id, user, "sme", [card_path(card_id), reviews_path(key)])
    return new


def flag_missed_rule(repo_key: str, candidate_id: str, user: str, notes: str = "") -> dict[str, Any]:
    """Record that a candidate disposed of as `not_a_rule` is a rule (tag `missed_rule`)."""
    _check_key(repo_key)
    candidate_path(candidate_id)
    get_manifest(repo_key)
    event = {"at": _now(), "user": user, "role": "sme", "candidate_id": candidate_id,
             "action": "flag_missed_rule", "tags": ["missed_rule"], "notes": notes}
    with _locked():
        _append_review(repo_key, event)
        _commit("flag_missed_rule", candidate_id, user, "sme", [reviews_path(repo_key)])
    return event


def frozen_and_feedback(repo_key: str, path: str) -> dict[str, list[dict[str, Any]]]:
    """What the next run's extractor gets for one file (skills/sme-feedback-loop.md)."""
    cards = list_cards(repo_key)
    in_file = [c for c in cards if (c.get("source") or {}).get("path") == path]
    keep = ("id", "name", "type", "source", "outputs", "covers_candidates")
    frozen = [{k: copy.deepcopy(c[k]) for k in keep if k in c} for c in in_file if c.get("status") in FROZEN]
    feedback: list[dict[str, Any]] = []
    for c in in_file:
        if c.get("status") == "rejected":
            review = c.get("review") or {}
            feedback.append({"id": c["id"], "card": {k: v for k, v in c.items() if k != "history"},
                             "tags": list(review.get("tags", [])), "notes": review.get("notes", "")})
    covered = {cid for c in cards if c.get("status") != "rejected" for cid in c.get("covers_candidates", [])}
    flags: dict[str, dict[str, Any]] = {}
    for ev in load_reviews(repo_key):
        cid = ev.get("candidate_id")
        if (ev.get("action") == "flag_missed_rule" and cid and candidate_path(cid) == path
                and cid not in covered):
            flags[cid] = {"candidate_id": cid, "tags": ["missed_rule"], "notes": ev.get("notes", "")}
    feedback += [flags[k] for k in sorted(flags, key=_cand_sort)]
    return {"frozen": frozen, "feedback": feedback}


# ── lint ───────────────────────────────────────────────────────────────────────────────


def _cycles(graph: Mapping[str, list[str]]) -> list[list[str]]:
    """Strongly connected components with a cycle (Tarjan), each sorted; sorted overall."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    out: list[list[str]] = []

    def visit(v: str) -> None:
        index[v] = low[v] = len(index)
        stack.append(v)
        on.add(v)
        for w in graph.get(v, []):
            if w not in graph:
                continue
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1 or v in graph.get(v, []):
                out.append(sorted(comp))

    for v in sorted(graph):
        if v not in index:
            visit(v)
    return sorted(out)


def lint(repo_key: str) -> list[str]:
    """Problems in the stored cards: schema failures, missing depends_on targets,
    dependency cycles and duplicate binding keys. Empty when clean."""
    cards = list_cards(repo_key)
    ids = {c.get("id") for c in cards}
    problems: list[str] = []
    for c in cards:
        cid = c.get("id", "?")
        problems += [f"{cid}: schema: {e}" for e in validate_card(c)]
        problems += [f"{cid}: depends_on {d} does not exist" for d in c.get("depends_on", []) if d not in ids]
    graph = {c["id"]: list(c.get("depends_on", [])) for c in cards if "id" in c}
    problems += [f"dependency cycle: {' -> '.join(comp + comp[:1])}" for comp in _cycles(graph)]
    by_bk: dict[str, list[str]] = defaultdict(list)
    for c in cards:
        if c.get("binding_key"):
            by_bk[c["binding_key"]].append(c.get("id", "?"))
    problems += [f"duplicate binding_key {bk}: {', '.join(sorted(v))}"
                 for bk, v in sorted(by_bk.items()) if len(v) > 1]
    return problems


# ── generated views ────────────────────────────────────────────────────────────────────


def _cell(v: Any) -> str:
    if v is None or v == "" or v == []:
        return "—"
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, sort_keys=True)
    return s.replace("|", "\\|").replace("\n", " ")


def _expr(e: str) -> str:
    try:
        return f"`{render(e)}`"
    except NotationError:
        return f"`{e}` (does not parse)"


def _assignments(then: Mapping[str, str]) -> str:
    return ", ".join(f"**{k}** = {_expr(v)}" for k, v in then.items())


def logic_lines(logic: Mapping[str, Any]) -> list[str]:
    """Markdown lines for a logic block: rendered notation, decisions as numbered WHEN/THEN."""
    kind = logic.get("kind", "?")
    policy = f" · hit policy: {logic['hit_policy']}" if logic.get("hit_policy") else ""
    lines = [f"Kind: **{kind}**{policy}", ""]
    if logic.get("applies_when"):
        lines.append(f"- Applies when {_expr(logic['applies_when'])}")
    for name, e in (logic.get("define") or {}).items():
        lines.append(f"- Let **{name}** = {_expr(e)}")
    if lines[-1] != "":
        lines.append("")
    if kind in ("decision", "classification"):
        for i, r in enumerate(logic.get("rules", []), 1):
            if r.get("otherwise"):
                lines.append(f"{i}. OTHERWISE {_assignments(r.get('then', {}))}")
            else:
                lines.append(f"{i}. WHEN {_expr(r.get('when', ''))} THEN {_assignments(r.get('then', {}))}")
    elif kind == "calculation":
        lines += [f"- **{k}** = {_expr(v)}" for k, v in (logic.get("result") or {}).items()]
    elif kind == "invariant":
        lines.append(f"- Always true afterwards: {_expr(logic.get('holds', ''))}")
    for q in logic.get("requires", []):
        enforced = "enforced" if q.get("enforced") else "not enforced"
        lines.append(f"- Requires {_expr(q.get('expr', ''))} ({enforced})")
    return lines


def logic_text(logic: Mapping[str, Any]) -> str:
    """Plain text of a logic block (rendered and raw), for full-text search."""
    exprs: list[str] = []
    if logic.get("applies_when"):
        exprs.append(logic["applies_when"])
    exprs += list((logic.get("define") or {}).values())
    for r in logic.get("rules", []):
        exprs += ([r["when"]] if "when" in r else []) + list(r.get("then", {}).values())
    exprs += list((logic.get("result") or {}).values())
    exprs += [logic["holds"]] if "holds" in logic else []
    out = []
    for e in exprs:
        try:
            out.append(render(e))
        except NotationError:
            pass
        out.append(e)
    return "\n".join(out)


def _source_ref(card: Mapping[str, Any]) -> str:
    src = card.get("source") or {}
    lines = src.get("lines") or {}
    return f"{src.get('path', '?')}:{lines.get('start', '?')}–{lines.get('end', '?')}"


def _feeds(cards: list[Mapping[str, Any]]) -> dict[str, list[str]]:
    feeds: dict[str, list[str]] = defaultdict(list)
    for c in cards:
        for d in c.get("depends_on", []):
            feeds[d].append(c["id"])
    return {k: sorted(v) for k, v in feeds.items()}


def _verification(card: Mapping[str, Any]) -> list[str]:
    ev = card.get("evidence") or {}
    vectors = card.get("test_vectors", [])
    lines = []
    state = evidence_state(ev)
    if not ev:
        lines.append("- Not checked yet.")
    elif state == "not_run":
        lines.append(f"- Evidence check **not run** ({ev.get('reason') or 'no reason given'}).")
    elif state == "passed":
        n = ev.get("cases_checked")
        e7 = f" E7 compared the notation with the real code on {n} cases; all matched." if n else ""
        lines.append(f"- Evidence check **passed** (E1–E7).{e7}")
    else:
        failed = [g for g, ok in (ev.get("gates") or {}).items() if not ok]
        lines.append(f"- Evidence check **failed**{': ' + ', '.join(failed) if failed else ''}.")
    for m in ev.get("e7_messages", []):
        lines.append(f"- E7: {m}")
    checked = [v for v in vectors if v.get("passed") is not None]
    passed = sum(1 for v in checked if v.get("passed"))
    tally = f" ({passed} of {len(checked)} passed)" if checked else ""
    lines.append(f"- Test vectors: {len(vectors)}{tally}")
    return lines


def _mermaid_id(card_id: str) -> str:
    return card_id.replace("-", "_")


def render_rules_md(manifest: Mapping[str, Any], cards: list[Mapping[str, Any]], generated_at: str) -> str:
    key = manifest["key"]
    order = card_statuses()
    counts: dict[str, int] = defaultdict(int)
    for c in cards:
        counts[c.get("status", "?")] += 1
    count_text = ", ".join(f"{s}: {counts[s]}" for s in sorted(counts, key=lambda s: (s not in order,
                           order.index(s) if s in order else 0, s)))
    commit = manifest.get("commit")
    out = [f"# Business rules: {manifest.get('name') or key} ({key})", "",
           "> Generated by `python -m scripts.store_manager regenerate`. Don't edit by hand: "
           "the Rule Cards in the Store are the source of truth.", "",
           f"- **Repository:** {manifest.get('url') or '—'}",
           f"- **Commit:** {f'`{commit}`' if commit else '—'}",
           f"- **Generated:** {generated_at}",
           f"- **Cards:** {len(cards)}" + (f" ({count_text})" if cards else ""), "",
           "## Rule index", ""]
    if not cards:
        return "\n".join(out + ["_No cards yet._", ""])
    out += ["| ID | Name | Type | Status | Source |", "|---|---|---|---|---|"]
    out += [f"| {c['id']} | {_cell(c.get('name'))} | {c.get('type')} | {c.get('status')} | "
            f"`{_source_ref(c)}` |" for c in cards]
    ids = {c["id"] for c in cards}
    out += ["", "## Dependency graph", "", "```mermaid", "flowchart LR"]
    for c in cards:
        label = f"{c['id']}<br/>{c.get('name', '')}".replace('"', "#quot;")
        out.append(f'  {_mermaid_id(c["id"])}["{label}"]:::{c.get("status", "unknown")}')
    for c in cards:
        for d in c.get("depends_on", []):
            if d in ids:
                out.append(f"  {_mermaid_id(d)} --> {_mermaid_id(c['id'])}")
    out += ["  classDef approved fill:#dcfce7,stroke:#15803d",
            "  classDef approved_with_edits fill:#dcfce7,stroke:#15803d",
            "  classDef in_review fill:#fef9c3,stroke:#a16207",
            "  classDef rejected fill:#fee2e2,stroke:#b91c1c",
            "  classDef evidence_failed fill:#fee2e2,stroke:#b91c1c,stroke-dasharray:4 2",
            "```", ""]
    feeds = _feeds(cards)
    for c in cards:
        src = c.get("source") or {}
        short = f" @ `{src['commit'][:7]}`" if src.get("commit") else ""
        out += [f"## {c['id']}: {_cell(c.get('name'))}", "",
                "| | |", "|---|---|",
                f"| **Type** | {c.get('type')} |",
                f"| **Symbol** | `{src.get('symbol', '?')}` |",
                f"| **Source** | `{_source_ref(c)}`{short} |",
                f"| **Depends on** | {', '.join(c.get('depends_on', [])) or '—'} |",
                f"| **Feeds** | {', '.join(feeds.get(c['id'], [])) or '—'} |",
                f"| **Status** | {c.get('status')} |",
                f"| **Version** | {c.get('version', '—')} |", "",
                "### In plain English", "", c.get("statement", ""), ""]
        for title, fields in (("Inputs", c.get("inputs", [])), ("Outputs", c.get("outputs", []))):
            out += [f"### {title}", ""]
            if fields:
                out += ["| Name | Business term | Type | Unit |", "|---|---|---|---|"]
                out += [f"| `{f.get('name')}` | {_cell(f.get('term'))} | {f.get('type')} | "
                        f"{_cell(f.get('unit'))} |" for f in fields]
            else:
                out.append("None.")
            out.append("")
        out += ["### Logic", "", *logic_lines(c.get("logic") or {}), "", "### Parameters", ""]
        params = c.get("parameters", [])
        if params:
            out += ["| Name | Class | Value | Unit | Where |", "|---|---|---|---|---|"]
            for p in params:
                loc = p.get("location") or {}
                out.append(f"| `{p.get('name')}` | {p.get('class')} | {_cell(p.get('value'))} | "
                           f"{_cell(p.get('unit'))} | `{loc.get('path', '?')}:{loc.get('line', '?')}` |")
        else:
            out.append("None.")
        out += ["", "### Exceptions", ""]
        excs = c.get("exceptions", [])
        if excs:
            out += ["| Class | Situation | What the code does today | SME question |", "|---|---|---|---|"]
            out += [f"| {e.get('class')} | {_cell(e.get('situation'))} | {_cell(e.get('handling'))} | "
                    f"{_cell(e.get('sme_question'))} |" for e in excs]
        else:
            out.append("None.")
        out += ["", "### Verification", "", *_verification(c), "",
                "### Notes", "", c.get("notes") or "None.", ""]
    return "\n".join(out)


def _latest_dispositions(repo_key: str) -> dict[str, tuple[str, list[dict], list[dict] | None]]:
    """path -> (run_id, dispositions, facts candidates or None), from the latest normal run per file."""
    latest: dict[str, tuple[str, list[dict], list[dict] | None]] = {}
    for run in list_runs(repo_key):
        if run.get("mode") != "normal":
            continue
        rdir = run_dir(run["run_id"])
        dp = rdir / "dispositions.json"
        if not dp.exists():
            continue
        for path, rows in jsonio.load(dp).items():
            fp = rdir / "facts" / f"{path}.json"
            cands = jsonio.load(fp).get("candidates") if fp.exists() else None
            latest[path] = (run["run_id"], rows, cands)
    return latest


def render_coverage_md(manifest: Mapping[str, Any], latest: Mapping[str, tuple], generated_at: str) -> str:
    key = manifest["key"]
    out = [f"# Coverage: {manifest.get('name') or key} ({key})", "",
           "> Generated by `python -m scripts.store_manager regenerate`. Every candidate the AST found, "
           "with its disposition from the latest normal run that processed the file.", "",
           f"- **Generated:** {generated_at}", ""]
    manifest_files = [f["path"] if isinstance(f, Mapping) else f for f in manifest.get("files", [])]
    paths = sorted(set(manifest_files) | set(latest))
    if not paths:
        return "\n".join(out + ["_No files yet._", ""])
    out += ["| File | Candidates | rule | not_a_rule | covered_by_frozen | missing | Run |",
            "|---|---|---|---|---|---|---|"]
    sections: list[str] = []
    for path in paths:
        if path not in latest:
            out.append(f"| `{path}` | — | — | — | — | — | not processed yet |")
            continue
        run_id, rows, cands = latest[path]
        by_cand = {r.get("candidate_id"): r for r in rows}
        kinds = {c["id"]: c.get("kinds", []) for c in cands} if cands is not None else {}
        all_ids = sorted(set(by_cand) | set(kinds), key=_cand_sort)
        tally = defaultdict(int)
        no_facts = "" if cands is not None else " (No facts saved.)"
        sections += [f"## `{path}`", "", f"From {run_id}.{no_facts}",
                     "", "| Candidate | Kinds | Decision | Card / reason |", "|---|---|---|---|"]
        for cid in all_ids:
            r = by_cand.get(cid)
            if r is None:
                tally["missing"] += 1
                sections.append(f"| `{cid}` | {', '.join(kinds.get(cid, []))} | **MISSING** | — |")
                continue
            decision = r.get("decision", "?")
            tally[decision] += 1
            detail = {"rule": r.get("card_id") or r.get("card_ref"), "covered_by_frozen": r.get("frozen_id"),
                      "not_a_rule": r.get("reason")}.get(decision)
            unknown = " (not in facts)" if cands is not None and cid not in kinds else ""
            sections.append(f"| `{cid}`{unknown} | {', '.join(kinds.get(cid, [])) or '—'} | {decision} | "
                            f"{_cell(detail)} |")
        sections.append("")
        out.append(f"| `{path}` | {len(all_ids)} | {tally['rule']} | {tally['not_a_rule']} | "
                   f"{tally['covered_by_frozen']} | {tally['missing']} | {run_id} |")
    return "\n".join(out + [""] + sections)


def build_graph(cards: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Nodes are cards; an edge goes from a dependency to the card that uses it (it feeds it)."""
    ids = {c["id"] for c in cards}
    nodes = [{"id": c["id"], "name": c.get("name"), "type": c.get("type"), "status": c.get("status")}
             for c in cards]
    edges = sorted({(d, c["id"]) for c in cards for d in c.get("depends_on", []) if d in ids})
    return {"nodes": nodes, "edges": [{"from": a, "to": b} for a, b in edges]}


def _terms(card: Mapping[str, Any]) -> str:
    parts: list[str] = []
    for f in card.get("inputs", []) + card.get("outputs", []):
        parts += [f.get("name", ""), f.get("term", "")]
    for p in card.get("parameters", []):
        parts.append(p.get("name", ""))
    for e in card.get("exceptions", []):
        parts += [e.get("situation", ""), e.get("handling", "")]
    return "\n".join(p for p in parts if p)


def _write_search_index(repo_key: str, cards: list[Mapping[str, Any]], target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    os.close(fd)
    try:
        con = sqlite3.connect(tmp)
        try:
            con.execute("CREATE VIRTUAL TABLE cards USING fts5(id UNINDEXED, repo UNINDEXED, "
                        "status UNINDEXED, type, name, statement, logic_text, terms)")
            con.executemany("INSERT INTO cards VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
                (c["id"], repo_key, c.get("status"), c.get("type"), c.get("name"), c.get("statement"),
                 logic_text(c.get("logic") or {}), _terms(c)) for c in cards])
            con.commit()
        finally:
            con.close()
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def regenerate(repo_key: str, user: str = SYSTEM, role: str = SYSTEM) -> dict[str, Path]:
    """Rebuild `generated/<KEY>/` from the stored cards and runs. One commit."""
    manifest = get_manifest(repo_key)
    with _locked():
        cards = list_cards(repo_key)
        gdir = generated_dir(repo_key)
        now = _now()
        out = {"rules_md": gdir / "rules.md", "coverage_md": gdir / "coverage.md",
               "graph_json": gdir / "graph.json", "search_sqlite": gdir / "search.sqlite"}
        jsonio.write_text_atomic(render_rules_md(manifest, cards, now), out["rules_md"])
        jsonio.write_text_atomic(render_coverage_md(manifest, _latest_dispositions(repo_key), now),
                                 out["coverage_md"])
        jsonio.dump(build_graph(cards), out["graph_json"])
        _write_search_index(repo_key, cards, out["search_sqlite"])
        _commit("regenerate", repo_key, user, role, [gdir])
    return out


# ── demo seed ──────────────────────────────────────────────────────────────────────────

DEMO_KEY = "DEMO"
DEMO_EVIDENCE = {"passed": None, "reason": "demo: no code snapshot"}
_LANG = {".py": "python", ".java": "java", ".cbl": "cobol", ".sql": "sql"}


def _demo_draft(example: Mapping[str, Any], ref: str) -> dict[str, Any]:
    """Turn a golden example into a draft as an agent would write it, plus the system fields
    build_run fills before saving. The span hash is a stand-in: there is no source to hash."""
    c = copy.deepcopy(dict(example))
    for f in ("id", "version", "binding_key", "provenance", "review", "history", "evidence"):
        c.pop(f, None)
    c["draft_ref"] = ref
    c["status"] = "draft"
    src = {k: v for k, v in c["source"].items() if k in ("path", "symbol", "lines")}
    seed = f"demo::{src['path']}::{src['symbol']}::{src['lines']['start']}-{src['lines']['end']}"
    src.update(repo_key=DEMO_KEY, language=_LANG.get(PurePosixPath(src["path"]).suffix, "unknown"),
               span_hash="sha256:" + hashlib.sha256(seed.encode()).hexdigest())
    c["source"] = src
    dropped = [d for d in c.get("depends_on", []) if not DRAFT_REF_RE.match(d)]
    c["depends_on"] = [d for d in c.get("depends_on", []) if DRAFT_REF_RE.match(d)]
    if dropped:
        note = f"demo-seed: depends_on {', '.join(dropped)} removed (those cards are not in {DEMO_KEY})."
        c["notes"] = f"{c['notes']} {note}" if c.get("notes") else note
    for v in c.get("test_vectors", []):
        for f in ("observed", "notation_result", "passed"):
            v.pop(f, None)
    return c


def demo_seed() -> dict[str, Any]:
    """Load skills/examples/*.json into repo DEMO, approve one, reject one, regenerate."""
    if manifest_path(DEMO_KEY).exists():
        raise StoreError(f"{DEMO_KEY} is already seeded; use a fresh STORE_DIR to seed again")
    users = settings.load_users()
    runner = next(u["username"] for u in users if u["role"] == "runner")
    sme = next(u["username"] for u in users if u["role"] == "sme")
    examples = sorted((settings.REPO_ROOT / "skills" / "examples").glob("*.json"))
    register_repo({"key": DEMO_KEY, "name": "Demo: golden examples from other domains", "url": None,
                   "commit": None, "scope_paths": [], "include": [], "batch_size": 5, "adapter": None,
                   "policy_docs": [], "demo": True}, user=runner, role="runner")
    run_id = start_run(DEMO_KEY, 1, user=runner, role="runner")
    ids: dict[str, str] = {}
    for i, f in enumerate(examples, 1):
        draft = _demo_draft(jsonio.load(f), f"d{i}")
        disp = [{"candidate_id": cid, "decision": "rule", "card_ref": draft["draft_ref"]}
                for cid in draft["covers_candidates"]]
        mapping = save_drafts(run_id, draft["source"]["path"], [draft], disp,
                              {draft["draft_ref"]: DEMO_EVIDENCE}, user=runner, role="runner")
        ids[f.stem] = mapping[draft["draft_ref"]]
    finish_run(run_id, "completed", {"cards": len(ids), "files": len(ids)}, user=runner, role="runner")
    approved = ids["example-calculation"]
    rejected = ids["example-decision"]
    record_review(approved, sme, "approve", notes="Matches the code.")
    record_review(rejected, sme, "reject", ["missing_exception"],
                  "What happens when the credit override list can't be read?")
    regenerate(DEMO_KEY, user=runner, role="runner")
    return {"run_id": run_id, "cards": ids, "approved": approved, "rejected": rejected}


# ── CLI ────────────────────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.store_manager",
                                     description="The Store: the only writer to STORE_DIR.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create the Store (git repo + layout)")
    p = sub.add_parser("list", help="list cards")
    p.add_argument("--repo", required=True)
    p.add_argument("--status")
    p.add_argument("--type")
    p = sub.add_parser("show", help="print one card as JSON")
    p.add_argument("card_id")
    p = sub.add_parser("lint", help="check cards (schema, dependencies, cycles, binding keys)")
    p.add_argument("--repo", required=True)
    p = sub.add_parser("regenerate", help="rebuild generated/<KEY>/")
    p.add_argument("--repo", required=True)
    sub.add_parser("demo-seed",
                   help="load skills/examples into repo DEMO, approve one, reject one, regenerate")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "init":
            existed = (store_root() / ".git").is_dir()
            root = init_store()
            print(f"Store {'already exists' if existed else 'created'} at {root}")
        elif args.cmd == "list":
            for c in list_cards(args.repo, args.status, args.type):
                print(f"{c['id']}  {c.get('status', ''):<20} {c.get('type', ''):<12} {c.get('name', '')}")
        elif args.cmd == "show":
            print(jsonio.dumps(get_card(args.card_id)), end="")
        elif args.cmd == "lint":
            problems = lint(args.repo)
            for pr in problems:
                print(pr)
            print(f"{len(problems)} problem(s)")
            return 1 if problems else 0
        elif args.cmd == "regenerate":
            for name, path in regenerate(args.repo).items():
                print(f"{name}: {path}")
        elif args.cmd == "demo-seed":
            result = demo_seed()
            print(f"Seeded {DEMO_KEY} in {result['run_id']}: " + ", ".join(
                f"{k} -> {v}" for k, v in sorted(result["cards"].items())))
            print(f"approved {result['approved']}, rejected {result['rejected']}; "
                  f"see {generated_dir(DEMO_KEY) / 'rules.md'}")
    except StoreError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
