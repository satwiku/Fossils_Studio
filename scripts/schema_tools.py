"""JSON Schema helpers for Rule Cards and the extractor's tool output.

- `validate_card(card)`: readable schema errors for one Rule Card (gate E1).
- `extraction_tool_schema()`: the `submit_extraction` tool's input_schema, with the
  Rule Card schema inlined (the LLM API does not resolve external `$ref`s).
"""
from __future__ import annotations

import argparse
import copy
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from scripts.settings import REPO_ROOT

SCHEMA_DIR: Path = REPO_ROOT / "skills" / "schemas"
CARD_SCHEMA_PATH: Path = SCHEMA_DIR / "rule-card.schema.json"
EXTRACTION_SCHEMA_PATH: Path = SCHEMA_DIR / "extraction-output.schema.json"
CARD_REF = "rule-card.schema.json"


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _card_schema() -> dict[str, Any]:
    return _read(CARD_SCHEMA_PATH)


def card_schema() -> dict[str, Any]:
    """A copy of the Rule Card schema."""
    return copy.deepcopy(_card_schema())


def review_tags() -> list[str]:
    """The fixed SME tag list (schema enum), in schema order."""
    return list(_card_schema()["$defs"]["review"]["properties"]["tags"]["items"]["enum"])


def card_types() -> list[str]:
    return list(_card_schema()["properties"]["type"]["enum"])


def card_statuses() -> list[str]:
    return list(_card_schema()["properties"]["status"]["enum"])


def _path_str(path: Any) -> str:
    out = ""
    for part in path:
        out += f"[{part}]" if isinstance(part, int) else (f".{part}" if out else str(part))
    return out or "<root>"


def _errors(validator: Draft202012Validator, obj: Any) -> list[str]:
    errs = sorted(validator.iter_errors(obj), key=lambda e: (list(map(str, e.absolute_path)), e.message))
    return [f"{_path_str(e.absolute_path)}: {e.message}" for e in errs]


@lru_cache(maxsize=1)
def _card_validator() -> Draft202012Validator:
    return Draft202012Validator(_card_schema())


def validate_card(card: Any) -> list[str]:
    """Schema errors as `path: message` strings, sorted. Empty when the card is valid."""
    return _errors(_card_validator(), card)


def _external_refs(node: Any) -> list[str]:
    found: list[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "$ref" and isinstance(v, str) and not v.startswith("#"):
                found.append(v)
            else:
                found += _external_refs(v)
    elif isinstance(node, list):
        for v in node:
            found += _external_refs(v)
    return found


def extraction_tool_schema() -> dict[str, Any]:
    """`extraction-output.schema.json` with the Rule Card schema inlined.

    The card schema's internal `$defs` are hoisted to the top level so that its
    `#/$defs/...` references still resolve inside the combined document. `$id`s are
    dropped so `#` always means this document.
    """
    tool = _read(EXTRACTION_SCHEMA_PATH)
    card = card_schema()
    defs = card.pop("$defs", {})
    for key in ("$schema", "$id"):
        card.pop(key, None)
    tool.pop("$id", None)
    if tool["properties"]["cards"]["items"] != {"$ref": CARD_REF}:
        raise ValueError(f"{EXTRACTION_SCHEMA_PATH}: expected cards.items to be {{'$ref': '{CARD_REF}'}}")
    tool["properties"]["cards"]["items"] = card
    clash = set(defs) & set(tool.get("$defs", {}))
    if clash:
        raise ValueError(f"$defs name clash while inlining: {sorted(clash)}")
    tool["$defs"] = {**tool.get("$defs", {}), **defs}
    ext = _external_refs(tool)
    if ext:
        raise ValueError(f"external $ref left after inlining: {ext}")
    return tool


@lru_cache(maxsize=1)
def _extraction_validator() -> Draft202012Validator:
    return Draft202012Validator(extraction_tool_schema())


def validate_extraction(obj: Any) -> list[str]:
    """Schema errors for one extractor output (cards + dispositions), as `path: message`."""
    return _errors(_extraction_validator(), obj)


def validate(schema: dict[str, Any], obj: Any) -> list[str]:
    """Errors of `obj` against any JSON Schema (e.g. a tool's input_schema), as `path: message`."""
    return _errors(Draft202012Validator(schema), obj)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate Rule Cards or print the extraction tool schema.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="validate Rule Card JSON files")
    v.add_argument("paths", nargs="+")
    sub.add_parser("tool-schema", help="print the submit_extraction input_schema (card schema inlined)")
    args = parser.parse_args(argv)
    if args.cmd == "tool-schema":
        print(json.dumps(extraction_tool_schema(), sort_keys=True, indent=2))
        return 0
    failed = 0
    for p in args.paths:
        errs = validate_card(_read(Path(p)))
        print(f"{p}: {'ok' if not errs else f'{len(errs)} error(s)'}")
        for e in errs:
            print(f"  - {e}")
        failed += bool(errs)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
