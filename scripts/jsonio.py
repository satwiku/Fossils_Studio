"""Stable, atomic JSON files.

Every JSON file the project writes goes through `dump`: sorted keys, 2-space indent,
UTF-8, a trailing newline, and an atomic replace (temp file in the same folder, fsync,
then rename), so a reader never sees a half-written file and two runs produce the same bytes.
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path
from typing import Any


def dumps(obj: Any) -> str:
    """The canonical text form: sorted keys, 2-space indent, trailing newline."""
    return json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def dumps_line(obj: Any) -> str:
    """One JSON Lines record: sorted keys, compact, trailing newline."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n"


def write_bytes_atomic(data: bytes, path: str | Path) -> Path:
    """Write bytes to `path` atomically (temp file in the same folder, fsync, rename)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return path


def write_text_atomic(text: str, path: str | Path) -> Path:
    """Write UTF-8 text with `\\n` line endings to `path` atomically."""
    return write_bytes_atomic(text.encode("utf-8"), path)


def dump(obj: Any, path: str | Path) -> Path:
    """Write `obj` to `path` atomically. Parent folders are created. Returns the path."""
    text = dumps(obj)  # serialise first: a non-serialisable object never touches the disk
    return write_text_atomic(text, path)


def load(path: str | Path) -> Any:
    """Read a JSON file."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print a JSON file in the project's canonical form.")
    parser.add_argument("path", help="JSON file to read")
    args = parser.parse_args(argv)
    print(dumps(load(args.path)), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
