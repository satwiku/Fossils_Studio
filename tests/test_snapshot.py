import hashlib
import subprocess

import pytest

from scripts import snapshot_repo as sr
from scripts import store_manager as sm

FAKE_COMMIT = "1" * 40


@pytest.fixture
def src(tmp_path, monkeypatch):
    monkeypatch.setenv("STORE_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "ws"))
    s = tmp_path / "src"
    files = {
        "app/a.py": "x = 1\n",
        "app/sub/b.py": "def f():\n    return 2\n",
        "app/README.md": "readme\n",
        "app/__pycache__/a.cpython-312.pyc": "junk",
        "app/.DS_Store": "junk",
        "POLICY.md": "policy\n",
        "other/c.py": "out of scope\n",
    }
    for rel, text in files.items():
        (s / rel).parent.mkdir(parents=True, exist_ok=True)
        (s / rel).write_text(text)
    return s


def cfg(commit=FAKE_COMMIT, **over):
    c = {"key": "XT", "name": "Test", "url": "https://example.invalid/xt.git", "commit": commit,
         "scope_paths": ["app"], "include": ["**/*.py"], "batch_size": 1, "policy_docs": ["POLICY.md"],
         "adapter": "adapters/xt.py", "answer_key": "answer-keys/xt.yaml"}
    c.update(over)
    return c


def store_commits():
    out = subprocess.run(["git", "rev-list", "--count", "HEAD"], cwd=sm.store_root(), capture_output=True,
                         text=True, check=True).stdout
    return int(out)


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                           *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def test_snapshot_from_plain_folder(src):
    m = sr.snapshot(cfg(), from_folder=src)
    assert m["changed"] is True and m["commit_verified"] is False
    sha = hashlib.sha256(b"x = 1\n").hexdigest()
    assert m["files"][0] == {"path": "app/a.py", "sha256": sha}
    assert [f["path"] for f in m["files"]] == ["app/a.py", "app/sub/b.py"]
    assert m["batches"] == [{"batch": 1, "files": ["app/a.py"]}, {"batch": 2, "files": ["app/sub/b.py"]}]
    dest = sr.snapshot_dir("XT", FAKE_COMMIT)
    copied = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file())
    # no __pycache__, .DS_Store or other/
    assert copied == ["POLICY.md", "app/README.md", "app/a.py", "app/sub/b.py"]
    stored = sm.get_manifest("XT")
    assert "answer_key" not in stored and stored["files"] == m["files"]


def test_rerun_is_a_no_op_and_mismatch_is_an_error(src):
    sr.snapshot(cfg(), from_folder=src)
    n = store_commits()
    m = sr.snapshot(cfg(), from_folder=src)
    assert m["changed"] is False and store_commits() == n
    (sr.snapshot_dir("XT", FAKE_COMMIT) / "app/a.py").write_text("x = 2\n")
    with pytest.raises(sr.SnapshotError, match="does not match"):
        sr.snapshot(cfg(), from_folder=src)


def test_source_change_after_snapshot_is_an_error(src):
    sr.snapshot(cfg(), from_folder=src)
    (src / "app/sub/b.py").write_text("def f():\n    return 3\n")
    with pytest.raises(sr.SnapshotError, match="does not match"):
        sr.snapshot(cfg(), from_folder=src)


def test_git_folder_is_verified(src):
    git(src, "init", "-q")
    git(src, "add", "-A")
    git(src, "commit", "-q", "-m", "init")
    head = git(src, "rev-parse", "HEAD")
    m = sr.snapshot(cfg(commit=head), from_folder=src)
    assert m["commit_verified"] is True
    with pytest.raises(sr.SnapshotError, match="pinned to"):
        sr.snapshot(cfg(commit="2" * 40), from_folder=src)
    (src / "app/a.py").write_text("x = 99\n")
    with pytest.raises(sr.SnapshotError, match="local changes"):
        sr.snapshot(cfg(commit=head), from_folder=src)


def test_include_globs():
    rx = sr.glob_to_regex("**/*.py")
    assert rx.match("a.py") and rx.match("x/y/a.py") and not rx.match("a.pyc")
    assert not sr.glob_to_regex("*.py").match("x/a.py")


def test_no_matching_files_is_an_error(src):
    with pytest.raises(sr.SnapshotError, match="no files match"):
        sr.snapshot(cfg(include=["**/*.java"]), from_folder=src)


def test_short_commit_is_refused(src):
    with pytest.raises(sr.SnapshotError, match="40-hex"):
        sr.snapshot(cfg(commit="d6407909"), from_folder=src)
