"""Disbursement routing engine for procedure DISB-ROUTE-001 v0.1 (milestone DF1).

    request ──► request check ──► data check (before row 1) ──► rule model (GoRules ZEN) ──► decision
                (RequestError)     (HOLD / HLD-DATA)             7-row table, first hit

- **Request check:** the request must be a JSON object with exactly the contract's fields. An unknown
  field, or a missing or malformed `request_id` / `business_date`, raises `RequestError` (a 422 in the
  API later). Nothing is routed.
- **Data check:** the procedure's facts, plus the same-day prior amount (A3), must all be present and
  readable (A1, A2, A4, A5 in `scripts/disbursement_assumptions.py`). Otherwise the decision is
  HOLD / HLD-DATA with `matched_row: "data_check"`, and the table is not consulted. The check lives
  here and only here; the rule model receives checked inputs only (DECISIONS D56).
- **Rule model:** `decision/models/disbursement_routing.jdm.json`, evaluated with `zen-engine`.
  Amounts go in as JSON decimal literals, never as Python floats, and no number is read back from
  ZEN except the row number (ZEN returns numbers to Python as floats; D58).
- **Decision:** route, reason code, matched row, a one-sentence explanation built by fixed code from
  the matched row (no LLM), procedure ID and version, model version (hash of the model's canonical
  JSON) and the inputs used, including the combined amount.

CLI: `python -m scripts.decision_engine --case '{...}'` (add `--json` for the full decision).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import zen

from scripts import disbursement_assumptions as A
from scripts import jsonio
from scripts.settings import REPO_ROOT

PROCEDURE: dict[str, str] = {"id": "DISB-ROUTE-001", "version": "0.1"}
PROCEDURE_DETAILS: dict[str, Any] = {
    **PROCEDURE,
    "title": "Disbursement review routing procedure",
    "status": "draft",
    "date": "2026-12-16",
    "author": "Business SME",
    "business_owner": "Client Operations (synthetic)",
    "document": "docs/disbursement/DISB-ROUTE-001-procedure-v0.1.md",
    "synthetic": True,
}
MODEL_PATH: Path = REPO_ROOT / "decision" / "models" / "disbursement_routing.jdm.json"

# The request contract. Request fields are checked as request errors; facts go through the data
# check. A6/A7: the list is closed, so scope and workflow fields are rejected, never routed.
REQUEST_ONLY_FIELDS: tuple[str, ...] = ("request_id", "business_date")
FACT_FIELDS: tuple[str, ...] = (
    "amount",
    "same_day_prior_amount_to_payee",
    "payee_type",
    "payee_age_days",
    "contact_change_on_record",
    "days_since_contact_change",
    "account_restricted",
    "exploitation_concern",
    "method",
)
REQUEST_FIELDS: tuple[str, ...] = REQUEST_ONLY_FIELDS + FACT_FIELDS
NULLABLE_FACTS: frozenset[str] = frozenset({"days_since_contact_change"})  # A2

ROUTE_LABELS: dict[str, str] = {
    "STRAIGHT_THROUGH": "Straight through",
    "CALLBACK": "Callback",
    "SUPERVISOR_APPROVAL": "Supervisor approval",
    "HOLD": "Hold",
}
DATA_CHECK_ROW = "data_check"
# The reason code each row's explanation is written for (`_row_reason`). The engine refuses to explain
# a row with another reason code: it would describe the wrong rule (D61).
EXPLAINED_REASON_CODES: dict[int, str] = {1: "HLD-RESTRICT", 2: "HLD-EXPLOIT", 3: "SUP-LARGE",
                                          4: "SUP-NEWPAYEE", 5: "CBK-CONTACT", 6: "CBK-3P-WIRE", 7: "STP"}
_PARAM_LITERAL = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class RequestError(ValueError):
    """The request breaks the contract (not a routing outcome). `problems`: [{field, problem}]."""

    def __init__(self, problems: list[dict[str, str]]):
        self.problems = problems
        super().__init__("; ".join(f"{p['field']}: {p['problem']}" for p in problems))


class ModelError(RuntimeError):
    """The rule model file is not the shape this engine was written for."""


class EngineInvariantError(RuntimeError):
    """The engine was about to call the rule model with a value it must never see (D61)."""


@dataclass(frozen=True)
class RuleModel:
    path: Path
    version: str
    params: dict[str, Decimal]
    table_fields: tuple[str, ...]
    decision: Any  # zen.ZenDecision
    content: dict[str, Any] | None = None  # the parsed JDM, for the Rule view


# ---------------------------------------------------------------- rule model

def model_version(content: Any) -> str:
    """`mv-` + first 12 hex of sha256 over the canonical JSON (sorted keys, compact separators), so
    re-saving the file with another key order or indentation does not change it (D60)."""
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "mv-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def _node(content: dict[str, Any], node_id: str, node_type: str) -> dict[str, Any]:
    found = [n for n in content.get("nodes", []) if n.get("id") == node_id]
    if len(found) != 1 or found[0].get("type") != node_type:
        raise ModelError(f"expected exactly one {node_type} with id {node_id!r}")
    return found[0]


@lru_cache(maxsize=4)
def load_model(path: Path = MODEL_PATH) -> RuleModel:
    """Load the rule model file and check its shape (see `build_model`)."""
    return build_model(json.loads(Path(path).read_text(encoding="utf-8")), Path(path))


def build_model(content: dict[str, Any], path: Path = MODEL_PATH) -> RuleModel:
    """Check a parsed model and make it runnable, without touching disk (the mutation tests use this).

    Shape: named parameters (plain numbers), then a first-hit table whose rows are numbered 1..7 in
    order and whose last row is the catch-all."""
    params: dict[str, Decimal] = {}
    for expr in _node(content, "parameters", "expressionNode")["content"]["expressions"]:
        key, value = expr["key"], expr["value"]
        if not key.startswith("params.") or not _PARAM_LITERAL.fullmatch(value):
            raise ModelError(f"parameter {key!r} = {value!r}: expected params.<name> = a plain number")
        params[key.removeprefix("params.")] = Decimal(value)
    table = _node(content, "routing", "decisionTableNode")["content"]
    if table.get("hitPolicy") != "first":
        raise ModelError(f"routing table hit policy is {table.get('hitPolicy')!r}, expected 'first'")
    input_ids = [c["id"] for c in table["inputs"]]
    rules = table["rules"]
    numbers = [r.get("row") for r in rules]
    if numbers != [str(n) for n in range(1, len(rules) + 1)] or len(rules) != 7:
        raise ModelError(f"routing table rows must be numbered 1..7 in order, got {numbers}")
    if any(rules[-1].get(i, "") for i in input_ids):
        raise ModelError("row 7 must have no conditions (it is the catch-all)")
    decision = zen.ZenEngine().create_decision(json.dumps(content))
    decision.validate()
    return RuleModel(Path(path), model_version(content), params,
                     tuple(c["field"] for c in table["inputs"]), decision, content)


# The one null the rule model may receive: no contact change on record (A2), where row 5 states
# its own guard. Every other None means the data check was bypassed (D61).
NULL_ALLOWED: dict[str, tuple[str, Any]] = {"days_since_contact_change": ("contact_change_on_record", False)}


def check_model_inputs(sent: dict[str, Any]) -> None:
    """Engine invariant: never evaluate the table on a None (it fails open, D56) or a float (money is
    Decimal, D58). Raises EngineInvariantError instead of evaluating."""
    for field, value in sent.items():
        if value is None:
            guard = NULL_ALLOWED.get(field)
            if guard is None or sent.get(guard[0]) is not guard[1]:
                raise EngineInvariantError(
                    f"rule model called with {field}=None; the data check must run first (A1)")
        elif isinstance(value, float):
            raise EngineInvariantError(
                f"rule model called with float {field}={value!r}; money must be Decimal")


def evaluate_table(facts: dict[str, Any], model: RuleModel | None = None) -> dict[str, Any]:
    """Run the rule model on checked facts. Returns {row, route, reason_code}.

    Only the fields the table reads are sent, as JSON text so amounts stay exact decimals."""
    model = model or load_model()
    sent = {field: facts.get(field) for field in sorted(model.table_fields)}
    check_model_inputs(sent)
    parts = []
    for field, value in sent.items():
        literal = format(value, "f") if isinstance(value, Decimal) else json.dumps(value)
        parts.append(f"{json.dumps(field)}:{literal}")
    response = model.decision.evaluate("{" + ",".join(parts) + "}", {"trace": True})
    result = response["result"]
    row = int(result["row"])
    traced = response["trace"]["routing"]["traceData"]["index"] + 1
    if traced != row:
        raise ModelError(f"table reported row {row} but matched rule number {traced}")
    if EXPLAINED_REASON_CODES.get(row) != result["reason_code"]:
        raise ModelError(f"row {row} returned {result['reason_code']}, but row {row}'s explanation is "
                         f"for {EXPLAINED_REASON_CODES.get(row)}; the model and the engine disagree")
    return {"row": row, "route": result["route"], "reason_code": result["reason_code"]}


# ---------------------------------------------------------------- reading a request

# Python refuses to read integers longer than this by default (sys.int_info); fixed here so the limit
# does not depend on the interpreter's settings.
MAX_JSON_INTEGER_DIGITS = 4300


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a JSON value")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"the number {text[:20]}{'…' if len(text) > 20 else ''} is too large to read")
    return value


def _bounded_int(text: str) -> int:
    digits = len(text) - text.startswith("-")
    if digits > MAX_JSON_INTEGER_DIGITS:
        raise ValueError(f"a whole number with {digits} digits is longer than this service reads "
                         f"(at most {MAX_JSON_INTEGER_DIGITS})")
    return int(text)


# Levels of arrays and objects, counting the request object itself (a valid request has 1). Fixed well
# below the parser's limit (Python's recursion limit, about 1000) and pydantic's when the response is
# written (it fails from 256 levels inside a field), so the limit depends on neither.
MAX_JSON_DEPTH = 64
_TOO_DEEP = f"arrays and objects are nested more than {MAX_JSON_DEPTH} levels deep"
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")
_SURROGATE_FOUND = "a string holds a lone surrogate (such as \\ud800), which is not valid Unicode"


def _check_parsed(value: Any) -> None:
    """Raise ValueError when `value` nests too deeply or a string in it (keys included) holds a lone
    surrogate. A loop, not recursion, so the check itself can't hit the recursion limit."""
    pending: list[tuple[Any, int]] = [(value, 1)]
    while pending:
        item, depth = pending.pop()
        if isinstance(item, str):
            if _LONE_SURROGATE.search(item):
                raise ValueError(_SURROGATE_FOUND)
        elif isinstance(item, (dict, list)):
            if depth > MAX_JSON_DEPTH:
                raise ValueError(_TOO_DEEP)
            children = [*item, *item.values()] if isinstance(item, dict) else item
            pending.extend((child, depth + 1) for child in children)


def loads_request(raw: str | bytes) -> Any:
    """Parse a request as strict JSON, or raise ValueError saying why not (D70).

    Python's json also reads NaN, Infinity and -Infinity, turns a number like 1e999 into infinity,
    fails with a bare ValueError on an integer over 4300 digits, reads a lone surrogate such as
    "\\ud800" (escaped, or as raw bytes) into a string that can't be written as UTF-8, and raises
    RecursionError on deep nesting. None of those can be recorded as JSON, so all of them are refused
    here, like any other invalid JSON (a 422 in the API, exit 2 in the CLI), and so is nesting deeper
    than MAX_JSON_DEPTH. `json.JSONDecodeError` and `UnicodeDecodeError` are ValueErrors too. A
    surrogate pair is ordinary text: json joins it into one character.
    """
    try:
        value = json.loads(raw, parse_constant=_no_constant, parse_float=_finite_float,
                           parse_int=_bounded_int)
    except RecursionError:
        raise ValueError(_TOO_DEEP) from None
    _check_parsed(value)
    return value


# ---------------------------------------------------------------- checks

def check_request(request: Any) -> None:
    """Raise RequestError when the request breaks the contract (not a routing outcome)."""
    if not isinstance(request, dict):
        raise RequestError([{"field": "(request)", "problem": "must be a JSON object"}])
    problems = [{"field": f, "problem": "unknown field (not in the request contract)"}
                for f in sorted(set(request) - set(REQUEST_FIELDS))]
    rid = request.get("request_id")
    if not isinstance(rid, str) or not rid.strip():
        problems.append({"field": "request_id", "problem": "required, a non-empty string"})
    bdate = request.get("business_date")
    try:
        if not isinstance(bdate, str) or not _ISO_DATE.fullmatch(bdate):
            raise ValueError
        date.fromisoformat(bdate)
    except ValueError:
        problems.append({"field": "business_date", "problem": "required, a date as YYYY-MM-DD"})
    if problems:
        raise RequestError(problems)


def data_check(request: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """The data check before row 1. Returns (checked facts, problems); facts are complete only when
    there are no problems. Every problem is reported, not just the first."""
    found: dict[str, str] = {}
    facts: dict[str, Any] = {}
    for field in FACT_FIELDS:
        if field not in request:
            found[field] = "missing"
        elif request[field] is None and field not in NULLABLE_FACTS:
            found[field] = "is null (missing)"
    for field, allow_zero in (("amount", False), ("same_day_prior_amount_to_payee", True)):
        if field not in found:
            facts[field], problem = A.amount_problem(request[field], allow_zero=allow_zero)
            if problem:
                found[field] = problem
    for field, allowed in (("payee_type", A.PAYEE_TYPES), ("method", A.METHODS)):
        if field not in found:
            if request[field] in allowed:
                facts[field] = request[field]
            else:
                found[field] = f"{request[field]!r} is not one of {', '.join(allowed)}"
    for field in ("account_restricted", "exploitation_concern"):
        if field not in found:
            if isinstance(request[field], bool):
                facts[field] = request[field]
            else:
                found[field] = f"must be true or false (got {request[field]!r})"
    if "payee_age_days" not in found:
        if problem := A.days_problem(request["payee_age_days"]):
            found["payee_age_days"] = problem
        else:
            facts["payee_age_days"] = request["payee_age_days"]
    contact = ("contact_change_on_record", "days_since_contact_change")
    for field, problem in A.contact_change_problems(*(request.get(f) for f in contact)).items():
        found.setdefault(field, problem)  # "missing" wins over the A2 message
    for field in contact:
        if field not in found:
            facts[field] = request[field]
    if "amount" not in found and "same_day_prior_amount_to_payee" not in found:
        facts["combined_amount"] = A.combined_amount(facts["amount"], facts["same_day_prior_amount_to_payee"])
    problems = [{"field": f, "problem": found[f]} for f in FACT_FIELDS if f in found]
    return facts, problems


# What the data check requires of each fact, in plain English, with the assumptions behind it.
DATA_CHECK_RULES: dict[str, tuple[str, tuple[str, ...]]] = {
    "amount": ("A plain number in dollars with at most 2 decimals, more than 0.00 "
               f"(at most {A.MAX_AMOUNT_INTEGER_DIGITS} digits before the point)", ("A5",)),
    "same_day_prior_amount_to_payee": ("The same format as the amount, 0.00 or more; \"0.00\" means no "
                                       "earlier request to this payee today", ("A3", "A5")),
    "payee_type": ("first_party or third_party", ("A5",)),
    "payee_age_days": ("A whole number of days, 0 or more", ("A4", "A5")),
    "contact_change_on_record": ("true or false", ("A2",)),
    "days_since_contact_change": ("A whole number of days, 0 or more, when a contact change is on record; "
                                  "null when none is", ("A2", "A4")),
    "account_restricted": ("true or false", ()),
    "exploitation_concern": ("true or false", ()),
    "method": ("wire, ach or check", ("A5",)),
}


# ---------------------------------------------------------------- explanation

def money(value: Decimal) -> str:
    return f"${value:,.2f}"


def _days_ago(n: int) -> str:
    return "today (0 days ago)" if n == 0 else ("1 day ago" if n == 1 else f"{n:,} days ago")


def _amount_phrase(facts: dict[str, Any]) -> str:
    prior = facts["same_day_prior_amount_to_payee"]
    if prior == 0:
        return f"amount {money(facts['amount'])}"
    return (f"combined amount {money(facts['combined_amount'])} (this request {money(facts['amount'])} plus "
            f"{money(prior)} earlier today to the same payee)")


def _row_reason(row: int, facts: dict[str, Any], p: dict[str, Decimal]) -> str:
    amount = _amount_phrase(facts) if row in (3, 4, 6) else ""
    if row == 1:
        return "the account has a restriction (a legal hold, deceased flag or freeze)"
    if row == 2:
        return "staff have recorded a concern of financial exploitation"
    if row == 3:
        return f"the {amount} is {money(p['large_amount'])} or more"
    if row == 4:
        return (f"the {amount} is {money(p['new_payee_amount'])} or more, and the payee is third party and "
                f"was added {_days_ago(facts['payee_age_days'])}, under {p['new_payee_age_days']} days")
    if row == 5:
        return (f"the client's contact details changed {_days_ago(facts['days_since_contact_change'])}, "
                f"{p['contact_change_days']} days or fewer")
    if row == 6:
        return (f"the {amount} is {money(p['third_party_wire_amount'])} or more, to a third-party payee, "
                "by wire")
    raise ValueError(f"no reason text for row {row}")


def explain(outcome: dict[str, Any], facts: dict[str, Any], problems: list[dict[str, str]],
            params: dict[str, Decimal]) -> str:
    """One plain-English sentence for the decision, built by fixed code from the matched row."""
    route = f"{ROUTE_LABELS[outcome['route']]} ({outcome['reason_code']})"
    if outcome["row"] == DATA_CHECK_ROW:
        listed = "; ".join(f"{p['field']} {p['problem']}" for p in problems)
        return (f"The data check before row 1 failed ({listed}), so the route is {route} "
                "and no row was checked.")
    if outcome["row"] == 7:
        return ("The data check before row 1 passed and none of rows 1 to 6 applies, "
                f"so row 7 sets the route: {route}.")
    return (f"The data check before row 1 passed, and row {outcome['row']} is the first row that applies: "
            f"{_row_reason(outcome['row'], facts, params)}, so the route is {route}.")


# ---------------------------------------------------------------- decide

def _plain(value: Any) -> Any:
    return format(value, "f") if isinstance(value, Decimal) else value


def decide(request: Any, model: RuleModel | None = None) -> dict[str, Any]:
    """Route one disbursement request. Raises RequestError for a contract breach.

    A1: the data check runs first; any problem gives HOLD / HLD-DATA before row 1 is looked at."""
    check_request(request)
    model = model or load_model()
    facts, problems = data_check(request)
    if problems:  # A1
        outcome: dict[str, Any] = {"row": DATA_CHECK_ROW, "route": "HOLD", "reason_code": "HLD-DATA"}
        used = {f: request[f] for f in REQUEST_FIELDS if f in request}
        used["combined_amount"] = _plain(facts.get("combined_amount"))
    else:
        outcome = evaluate_table(facts, model)
        used = {f: request[f] for f in REQUEST_ONLY_FIELDS}
        used.update({f: _plain(facts[f]) for f in (*FACT_FIELDS, "combined_amount")})
    return {
        "route": outcome["route"],
        "reason_code": outcome["reason_code"],
        "matched_row": outcome["row"],
        "explanation": explain(outcome, facts, problems, model.params),
        "data_problems": problems,
        "procedure": dict(PROCEDURE),
        "model_version": model.version,
        "inputs_used": used,
    }


# ---------------------------------------------------------------- Rule view

_OPERATOR_WORDS = {">=": "{} or more", ">": "more than {}", "<": "under {}", "<=": "{} or fewer"}
_VALUE_WORDS = {"first_party": "First party", "third_party": "Third party", "wire": "Wire", "ach": "ACH",
                "check": "Check"}


def _param_display(name: str, value: Decimal) -> str:
    return f"{value} days" if name.endswith("_days") else money(value)


def render_cell(cell: str, params: dict[str, Decimal]) -> str:
    """A table cell in plain English: '>= params.large_amount' -> '$250,000.00 or more'."""
    cell = cell.strip()
    if cell in ("true", "false"):
        return "Yes" if cell == "true" else "No"
    if len(cell) >= 2 and cell[0] == cell[-1] == '"':
        return _VALUE_WORDS.get(cell[1:-1], cell[1:-1])
    for op in ("<=", ">=", "<", ">"):
        if cell.startswith(op):
            operand = cell[len(op):].strip()
            name = operand.removeprefix("params.")
            if operand.startswith("params.") and name in params:
                return _OPERATOR_WORDS[op].format(_param_display(name, params[name]))
    return cell


def describe_rule(model: RuleModel | None = None) -> dict[str, Any]:
    """Everything the Rule view needs, read from the model itself: the data check (the step before row
    1), the columns, the 7 rows with each condition in plain English, the parameters, the assumptions,
    the procedure details and the model version."""
    model = model or load_model()
    content = model.content if model.content is not None else json.loads(model.path.read_text("utf-8"))
    table = _node(content, "routing", "decisionTableNode")["content"]
    columns = [{"id": c["id"], "field": c["field"], "label": c["name"]} for c in table["inputs"]]
    rows = []
    for rule in table["rules"]:
        conditions = [{"field": c["field"], "label": c["label"], "cell": rule[c["id"]],
                       "text": f"{c['label']}: {render_cell(rule[c['id']], model.params)}"}
                      for c in columns if rule.get(c["id"], "").strip()]
        route = json.loads(rule["route"])
        rows.append({
            "row": int(rule["row"]),
            "conditions": conditions,
            "when": " and ".join(c["text"] for c in conditions) or "Any request that reaches this row",
            "route": route,
            "route_label": ROUTE_LABELS[route],
            "reason_code": json.loads(rule["reason_code"]),
            "description": rule.get("_description", ""),
        })
    parameters = []
    for name, value in model.params.items():
        used = [r["row"] for r in rows if any(f"params.{name}" in c["cell"] for c in r["conditions"])]
        parameters.append({"name": name, "value": format(value, "f"),
                           "unit": "days" if name.endswith("_days") else "USD",
                           "display": _param_display(name, value), "used_in_rows": used})
    data_check_step = {
        "step": 0,
        "id": DATA_CHECK_ROW,
        "label": "Data check (before row 1)",
        "description": ("Every fact must be present and readable. If any is missing or unreadable, the route "
                        "is Hold (HLD-DATA) and no row is checked. A request that breaks the contract (an "
                        "unknown field, or a bad request_id or business_date) is rejected, not routed."),
        "route": "HOLD",
        "route_label": ROUTE_LABELS["HOLD"],
        "reason_code": "HLD-DATA",
        "checks": [{"field": f, "rule": rule, "assumptions": list(refs)}
                   for f, (rule, refs) in DATA_CHECK_RULES.items()],
    }
    return {
        "id": "disbursement-routing",
        "name": "Disbursement review routing",
        "procedure": dict(PROCEDURE_DETAILS),
        "model_version": model.version,
        "model_file": model.path.relative_to(REPO_ROOT).as_posix() if model.path.is_relative_to(REPO_ROOT)
        else model.path.name,
        "hit_policy": table["hitPolicy"],
        "steps": [data_check_step],
        "columns": columns,
        "rows": rows,
        "parameters": parameters,
        "assumptions": A.as_dicts(),
    }


# ---------------------------------------------------------------- CLI

def render(decision: dict[str, Any]) -> str:
    lines = [
        f"Route:        {ROUTE_LABELS[decision['route']]} ({decision['route']})",
        f"Reason code:  {decision['reason_code']}",
        f"Matched row:  {decision['matched_row']}",
        f"Explanation:  {decision['explanation']}",
        f"Procedure:    {decision['procedure']['id']} v{decision['procedure']['version']} · "
        f"model {decision['model_version']}",
    ]
    lines += [f"Data problem: {p['field']}: {p['problem']}" for p in decision["data_problems"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Route one disbursement request under DISB-ROUTE-001 v0.1 (data check, then the "
                    "GoRules table). Exit code 2 on a request error.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--case", help="the request as a JSON object")
    src.add_argument("--case-file", type=Path, help="a file holding the request as a JSON object")
    ap.add_argument("--json", action="store_true", help="print the full decision as JSON")
    args = ap.parse_args(argv)
    raw = args.case if args.case is not None else args.case_file.read_text(encoding="utf-8")
    try:
        request = loads_request(raw)
    except ValueError as exc:
        print(f"Request error: not valid JSON ({exc})", file=sys.stderr)
        return 2
    try:
        decision = decide(request)
    except RequestError as exc:
        for p in exc.problems:
            print(f"Request error: {p['field']}: {p['problem']}", file=sys.stderr)
        return 2
    print(jsonio.dumps(decision) if args.json else render(decision), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
