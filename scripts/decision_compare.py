"""Legacy versus rules engine, case by case, for the Compare view (DF2).

For each case in the legacy results file: the inputs, the legacy output, the engine output (computed
live) and the differences in route and reason code.

Until DF5 the legacy side is `decision/compare/mock_legacy_results.json`: **MOCK** data hand-written by
the Fossils team for UI development. It is not the Legacy engineer's code and not real legacy output, and
some of its outputs differ from the engine on purpose so the UI has differences to show. DF5 replaces the
file with the real legacy run.

CLI: `python -m scripts.decision_compare` (`--json` for everything).
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from scripts import decision_engine as E
from scripts import jsonio
from scripts.settings import REPO_ROOT

LEGACY_FILE: Path = REPO_ROOT / "decision" / "compare" / "mock_legacy_results.json"
COMPARED_FIELDS: tuple[str, ...] = ("route", "reason_code")


def load_legacy(path: Path = LEGACY_FILE) -> dict[str, Any]:
    data = jsonio.load(path)
    for key in ("mock", "label", "legacy_source", "cases"):
        if key not in data:
            raise ValueError(f"{Path(path).name}: missing top-level {key!r}")
    for case in data["cases"]:
        missing = [k for k in ("id", "title", "inputs", "legacy") if k not in case]
        missing += [f"legacy.{f}" for f in COMPARED_FIELDS if f not in case.get("legacy", {})]
        if missing:
            raise ValueError(f"{Path(path).name}: case {case.get('id')!r} lacks {missing}")
    return data


def compare_case(case: dict[str, Any], model: E.RuleModel | None = None) -> dict[str, Any]:
    try:
        d = E.decide(case["inputs"], model)
    except E.RequestError as exc:
        engine: dict[str, Any] = {"route": None, "reason_code": None, "matched_row": None,
                                  "explanation": f"Request error: {exc}"}
    else:
        engine = {k: d[k] for k in ("route", "reason_code", "matched_row", "explanation")}
    legacy = {f: case["legacy"].get(f) for f in COMPARED_FIELDS}
    differences = [{"field": f, "legacy": legacy[f], "engine": engine[f]}
                   for f in COMPARED_FIELDS if legacy[f] != engine[f]]
    return {"id": case["id"], "title": case["title"], "inputs": case["inputs"], "legacy": legacy,
            "engine": engine, "differences": differences, "match": not differences}


def compare_all(path: Path = LEGACY_FILE, model: E.RuleModel | None = None) -> dict[str, Any]:
    data = load_legacy(path)
    cases = [compare_case(c, model) for c in data["cases"]]
    differing = sum(not c["match"] for c in cases)
    return {
        "mock": bool(data["mock"]),
        "label": data["label"],
        "legacy_source": data["legacy_source"],
        "procedure": dict(E.PROCEDURE),
        "model_version": (model or E.load_model()).version,
        "compared_fields": list(COMPARED_FIELDS),
        "summary": {"cases": len(cases), "matching": len(cases) - differing, "differing": differing},
        "cases": cases,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compare legacy results with the rules engine, case by case.")
    ap.add_argument("--json", action="store_true", help="print the full comparison as JSON")
    args = ap.parse_args(argv)
    report = compare_all()
    if args.json:
        print(jsonio.dumps(report), end="")
        return 0
    if report["mock"]:
        print(f"MOCK: {report['label']}")
    s = report["summary"]
    print(f"{s['cases']} cases, {s['matching']} match, {s['differing']} differ · "
          f"model {report['model_version']}")
    for c in report["cases"]:
        mark = "  " if c["match"] else "≠ "
        legacy, engine = c["legacy"], c["engine"]
        left = f"{legacy['route']}/{legacy['reason_code']}"
        right = f"{engine['route']}/{engine['reason_code']} (row {engine['matched_row']})"
        print(f"{mark}{c['id']}  legacy {left:<36}  engine {right:<44}  {c['title']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
