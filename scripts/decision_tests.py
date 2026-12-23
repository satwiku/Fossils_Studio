"""Run the disbursement routing test cases: our boundary tests and the Business SME's golden tests.

One runner for pytest (`tests/test_decision_engine.py`), the mutation tests and the API
(`POST /api/v1/rules/disbursement-routing/tests`). Each case gives back its expected and actual outcome
and whether it passed.

- Boundary tests (ours): `decision/golden/boundary_tests.yaml`; format in that file's header.
- Golden tests (the Business SME's, D68): `answer-keys/disbursement-golden.json`, transcribed from the
  procedure document's "Disbursement routing golden tests" section. They use its seven input names;
  `golden_request` maps them to the 11-field request contract, and `golden_case` turns each one into the
  same case shape as a boundary test. `answer-keys/` is read only by evaluation (this module,
  `scripts/evaluate_run.py`) and `tests/` (CLAUDE.md rule 5), so the extractor never sees the expected
  answers.

CLI: `python -m scripts.decision_tests` (summary and failures; `--json` for everything).
"""
from __future__ import annotations

import argparse
import copy
import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

from scripts import decision_engine as E
from scripts import disbursement_assumptions as A
from scripts import jsonio
from scripts.settings import REPO_ROOT

SUITE_DIR: Path = REPO_ROOT / "decision" / "golden"
BOUNDARY_FILE: Path = SUITE_DIR / "boundary_tests.yaml"
# the Business SME's 11 golden tests (D68)
GOLDEN_FILE: Path = REPO_ROOT / "answer-keys" / "disbursement-golden.json"

# The golden file, in the Business SME's format ("How to run the tests" in the procedure document).
GOLDEN_INPUTS: tuple[str, ...] = ("account_restricted", "exploitation_concern", "amount", "payee_type",
                                  "payee_age_days", "days_since_contact_change", "method")
GOLDEN_CASE_KEYS: frozenset[str] = frozenset({"id", "title", "procedure_row", "inputs", "expected_route",
                                              "expected_reason_code", "expected_row"})
GOLDEN_KEYS: frozenset[str] = frozenset({"source", "golden", "procedure", "cases"})
# The day the golden tests were added. The days are given directly, so the date changes nothing.
GOLDEN_BUSINESS_DATE = "2026-12-21"
_GOLDEN_AMOUNT = re.compile(r"[0-9]+\.[0-9]{2}")  # "300000.00": 2 decimals, no commas
_PROCEDURE_ROW = re.compile(r"Row ([1-7])")
REASON_CODES: frozenset[str] = frozenset(E.EXPLAINED_REASON_CODES.values()) | {"HLD-DATA"}


class GoldenError(ValueError):
    """The golden file holds something the mapping doesn't recognise. It is never guessed (D68)."""


def _golden_input(case_id: str, field: str, value: Any) -> Any:
    """One of the seven golden inputs, checked. null (the golden file's "missing") stays null."""
    if value is None:
        return None
    if field in ("account_restricted", "exploitation_concern"):
        if isinstance(value, bool):
            return value
    elif field == "amount":
        if isinstance(value, str) and _GOLDEN_AMOUNT.fullmatch(value):
            return value
        # a JSON number, read as Decimal (never a float): exact, so it can be written with 2 decimals
        if isinstance(value, (Decimal, int)) and not isinstance(value, bool) and value >= 0 \
                and Decimal(value) == Decimal(value).quantize(A.CENT):
            return f"{Decimal(value):.2f}"
    elif field == "payee_type":
        if value in A.PAYEE_TYPES:
            return value
    elif field == "method":
        if value in A.METHODS:
            return value
    elif field in ("payee_age_days", "days_since_contact_change"):
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    raise GoldenError(f"{case_id}: inputs.{field}: {value!r} is not a value the mapping recognises")


def golden_request(case_id: str, inputs: Any) -> dict[str, Any]:
    """The mapping from the Business SME's seven inputs to our 11-field request contract (D68).

    - request_id is the test ID; business_date is GOLDEN_BUSINESS_DATE.
    - same_day_prior_amount_to_payee is "0.00": no golden case is a split request.
    - days_since_contact_change null means no contact change on record (contact_change_on_record false,
      days null); a number means a change on record that many days ago. Any other null means missing:
      it is sent as null, so the data check reports it and gives HOLD / HLD-DATA. This reading is recorded
      with A2 until the Business SME or the Extraction engineer confirms it.
    Any value or key it doesn't recognise raises GoldenError naming the case and the field.
    """
    if not isinstance(inputs, dict):
        raise GoldenError(f"{case_id}: inputs: must be an object with {', '.join(GOLDEN_INPUTS)}")
    if absent := sorted(set(GOLDEN_INPUTS) - set(inputs)):
        raise GoldenError(f"{case_id}: inputs.{absent[0]}: missing (a missing value is written as null)")
    if unknown := sorted(set(inputs) - set(GOLDEN_INPUTS)):
        raise GoldenError(f"{case_id}: inputs.{unknown[0]}: not one of the golden input names")
    v = {f: _golden_input(case_id, f, inputs[f]) for f in GOLDEN_INPUTS}
    return {
        "request_id": case_id,
        "business_date": GOLDEN_BUSINESS_DATE,
        "amount": v["amount"],
        "same_day_prior_amount_to_payee": "0.00",
        "payee_type": v["payee_type"],
        "payee_age_days": v["payee_age_days"],
        "contact_change_on_record": v["days_since_contact_change"] is not None,
        "days_since_contact_change": v["days_since_contact_change"],
        "account_restricted": v["account_restricted"],
        "exploitation_concern": v["exploitation_concern"],
        "method": v["method"],
    }


def golden_case(raw: Any) -> dict[str, Any]:
    """One golden case as a case of the shared runner: id, title, inputs (the request), expect."""
    case_id = raw.get("id") if isinstance(raw, dict) else None
    if not isinstance(case_id, str) or not case_id.strip():
        raise GoldenError(f"case {raw!r}: id: required, a non-empty string")
    if absent := sorted(GOLDEN_CASE_KEYS - set(raw)):
        raise GoldenError(f"{case_id}: {absent[0]}: missing")
    if unknown := sorted(set(raw) - GOLDEN_CASE_KEYS):
        raise GoldenError(f"{case_id}: {unknown[0]}: not a golden case field")
    if not isinstance(raw["title"], str):
        raise GoldenError(f"{case_id}: title: must be text")
    request = golden_request(case_id, raw["inputs"])
    route, code, row, written = (raw["expected_route"], raw["expected_reason_code"], raw["expected_row"],
                                 raw["procedure_row"])
    if route not in E.ROUTE_LABELS:
        raise GoldenError(f"{case_id}: expected_route: {route!r} is not one of {', '.join(E.ROUTE_LABELS)}")
    if code not in REASON_CODES:
        raise GoldenError(f"{case_id}: expected_reason_code: {code!r} is not a reason code of the procedure")
    if not (row == E.DATA_CHECK_ROW or (type(row) is int and 1 <= row <= 7)):
        raise GoldenError(f"{case_id}: expected_row: {row!r} is not 1-7 or {E.DATA_CHECK_ROW!r}")
    # the procedure row as written: "Row 1" to "Row 7", or "General rules" for the data check
    m = _PROCEDURE_ROW.fullmatch(written) if isinstance(written, str) else None
    named = int(m.group(1)) if m else (E.DATA_CHECK_ROW if written == "General rules" else None)
    if named != row:
        raise GoldenError(f"{case_id}: procedure_row: {written!r} does not name expected_row {row!r}")
    missing = [f for f in E.FACT_FIELDS if request[f] is None and f not in E.NULLABLE_FACTS]
    return {"id": case_id, "title": raw["title"], "procedure_row": written, "inputs": request,
            "expect": {"route": route, "reason_code": code, "matched_row": row, "data_problems": missing}}


def load_golden(path: Path = GOLDEN_FILE) -> dict[str, Any]:
    """The golden file as a suite (source, golden, procedure, cases in the shared runner's shape)."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)  # never floats
    if not isinstance(data, dict) or set(data) != GOLDEN_KEYS:
        raise GoldenError(f"{path.name}: expected the keys {', '.join(sorted(GOLDEN_KEYS))}")
    if data["golden"] is not True:
        raise GoldenError(f"{path.name}: golden: must be true")
    if data["procedure"] != E.PROCEDURE:
        raise GoldenError(f"{path.name}: procedure: {data['procedure']!r} is not {E.PROCEDURE!r}")
    cases = [golden_case(c) for c in data["cases"]]
    ids = [c["id"] for c in cases]
    if len(set(ids)) != len(ids):
        raise GoldenError(f"{path.name}: test IDs repeat: {sorted({i for i in ids if ids.count(i) > 1})}")
    return {"source": data["source"], "golden": True, "procedure": data["procedure"], "cases": cases}


def load_suite(path: Path) -> dict[str, Any]:
    """A test file: the golden JSON through the mapping, or a boundary-style YAML file."""
    path = Path(path)
    if path.suffix == ".json":
        return load_golden(path)
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def build_request(base: dict[str, Any] | None, case: dict[str, Any]) -> dict[str, Any]:
    """The case's request: `base`, then `inputs` set over it, then `remove` taken out."""
    request = copy.deepcopy(base or {})
    request.update(copy.deepcopy(case.get("inputs") or {}))
    for field in case.get("remove") or []:
        request.pop(field, None)
    return request


def _passed(expected: dict[str, Any], actual: dict[str, Any]) -> bool:
    if "request_error" in expected:
        return sorted(expected["request_error"]) == actual.get("request_error")
    if "request_error" in actual:
        return False
    if any(expected[k] != actual[k] for k in ("route", "reason_code", "matched_row")):
        return False
    if "data_problems" in expected:
        return expected["data_problems"] == actual["data_problems"]
    return actual["reason_code"] == "HLD-DATA" or actual["data_problems"] == []


def run_case(case: dict[str, Any], base: dict[str, Any] | None,
             model: E.RuleModel | None = None) -> dict[str, Any]:
    """Run one case. `actual` holds route, reason code, row and the HLD-DATA fields, or the fields of a
    request error."""
    request = build_request(base, case)
    try:
        d = E.decide(request, model)
    except E.RequestError as exc:
        actual: dict[str, Any] = {"request_error": sorted(p["field"] for p in exc.problems)}
        explanation = str(exc)
    else:
        actual = {"route": d["route"], "reason_code": d["reason_code"], "matched_row": d["matched_row"],
                  "data_problems": [p["field"] for p in d["data_problems"]]}
        explanation = d["explanation"]
    expected = case["expect"]
    return {"id": case["id"], "title": case.get("title", ""), "inputs": request, "expected": expected,
            "actual": actual, "passed": _passed(expected, actual), "explanation": explanation}


def run_suite(path: Path, model: E.RuleModel | None = None) -> dict[str, Any]:
    """All cases of one file. A missing file (the golden tests, before they arrive) is reported, not run."""
    path = Path(path)
    if not path.exists():
        return {"file": path.name, "present": False, "golden": path == GOLDEN_FILE, "source": None,
                "cases": [], "note": f"{path.name} not delivered yet"}
    suite = load_suite(path)
    cases = [run_case(c, suite.get("base"), model) for c in suite["cases"]]
    return {"file": path.name, "present": True, "golden": bool(suite.get("golden")),
            "source": suite.get("source"), "cases": cases, "note": None}


def run_all(model: E.RuleModel | None = None) -> dict[str, Any]:
    """The boundary tests and the golden tests, with a summary."""
    suites = [run_suite(BOUNDARY_FILE, model), run_suite(GOLDEN_FILE, model)]
    cases = [c for s in suites for c in s["cases"]]
    passed = sum(c["passed"] for c in cases)
    m = model or E.load_model()
    return {
        "summary": {"total": len(cases), "passed": passed, "failed": len(cases) - passed,
                    "golden_present": suites[1]["present"]},
        "procedure": dict(E.PROCEDURE),
        "model_version": m.version,
        "suites": suites,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run the disbursement routing boundary and golden tests.")
    ap.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = ap.parse_args(argv)
    report = run_all()
    if args.json:
        print(jsonio.dumps(report), end="")
    else:
        s = report["summary"]
        print(f"{s['passed']}/{s['total']} passed, {s['failed']} failed · model {report['model_version']}")
        for suite in report["suites"]:
            n_passed = sum(c["passed"] for c in suite["cases"])
            status = f"{n_passed}/{len(suite['cases'])}" if suite["present"] else suite["note"]
            print(f"  {suite['file']}: {status}")
            for c in suite["cases"]:
                if not c["passed"]:
                    print(f"    FAIL {c['id']} {c['title']}: expected {c['expected']}, got {c['actual']}")
    return 0 if report["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
