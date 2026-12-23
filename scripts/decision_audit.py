"""Append-only audit log of disbursement routing decisions (DF2): `<WORKSPACE_DIR>/audit/decisions.jsonl`.

DEMO ONLY. `workspace/` is gitignored and local, so this log does not meet the procedure's record-keeping
rule (keep the route, reason code, procedure version, inputs and releaser for 7 years). It also records
no releaser yet: release is DF6. See docs/disbursement/PLAN.md.

One JSON line per decision made through the API: timestamp (UTC), request_id, inputs_used, the outputs
(route, reason code, matched row, explanation, data problems), procedure and model version. Lines are
only ever appended (one write per line, under a file lock); nothing rewrites or deletes them. Request
errors (422) are not decisions and are not logged. This is not `store/`, which only store_manager writes.

CLI: `python -m scripts.decision_audit --tail 5`.
"""
from __future__ import annotations

import argparse
import json
import os
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts import jsonio, settings

try:  # POSIX file lock; on other systems the thread lock alone serialises this process's writes
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

_LOCK = threading.Lock()
OUTPUT_FIELDS = ("route", "reason_code", "matched_row", "explanation", "data_problems")


def audit_path() -> Path:
    return settings.WORKSPACE_DIR / "audit" / "decisions.jsonl"


def entry_for(decision: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    stamp = (now or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="milliseconds")
    return {
        "timestamp": stamp.replace("+00:00", "Z"),
        "request_id": decision["inputs_used"].get("request_id"),
        "inputs_used": decision["inputs_used"],
        "outputs": {k: decision[k] for k in OUTPUT_FIELDS},
        "procedure": decision["procedure"],
        "model_version": decision["model_version"],
    }


def record(decision: dict[str, Any], path: Path | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Append one decision to the log and return the entry written."""
    path = Path(path or audit_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = entry_for(decision, now)
    line = jsonio.dumps_line(entry).encode("utf-8")
    with _LOCK:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            if fcntl:
                fcntl.flock(fd, fcntl.LOCK_EX)
            os.write(fd, line)
        finally:
            os.close(fd)  # closing releases the lock
    return entry


def read(path: Path | None = None) -> list[dict[str, Any]]:
    path = Path(path or audit_path())
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _count(text: str) -> int:
    """`--tail`: a whole number, 1 or more (`entries[-0:]` would be the whole log; D70)."""
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number, 1 or more")
    return value


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Show the last entries of the (demo-only) decision audit log.")
    ap.add_argument("--tail", type=_count, default=10,
                    help="how many of the latest entries to show (1 or more)")
    args = ap.parse_args(argv)
    entries = read()
    print(f"{audit_path()}: {len(entries)} entries")
    for e in entries[-args.tail:]:
        o = e["outputs"]
        print(f"{e['timestamp']}  {e['request_id']}  {o['route']} {o['reason_code']} row {o['matched_row']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
