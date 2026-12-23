"""Disbursement routing endpoints (DF2), all under /api/v1. Contract: docs/disbursement/api-contract-v0.md.

The request body of `evaluate` is read as raw JSON and handed to the engine unchanged, not validated by
FastAPI. That way a missing or unreadable fact reaches the data check and gives a normal 200 HOLD /
HLD-DATA decision, as the procedure requires. Only a request error (an unknown field, a bad request_id or
business_date, a body that isn't a JSON object) gives a 422. The `DisbursementRequest` model documents the
valid shape in the OpenAPI; it is not used to reject requests.
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from scripts import decision_audit, decision_compare, decision_tests
from scripts import decision_engine as E
from scripts.settings import REPO_ROOT
from studio.api.auth import require_user

# Every endpoint here needs a signed-in user (DF3, D65); 401 without a valid token.
router = APIRouter(prefix="/api/v1", tags=["disbursement-routing"], dependencies=[Depends(require_user)],
                   responses={401: {"description": "Not signed in, or the session has ended"}})

Route = Literal["STRAIGHT_THROUGH", "CALLBACK", "SUPERVISOR_APPROVAL", "HOLD"]
ReasonCode = Literal["STP", "CBK-CONTACT", "CBK-3P-WIRE", "SUP-LARGE", "SUP-NEWPAYEE", "HLD-RESTRICT",
                     "HLD-EXPLOIT", "HLD-DATA"]
EXAMPLE_REQUEST: dict[str, Any] = {
    "request_id": "SYN-0001",
    "business_date": "2026-12-18",
    "amount": "4800.00",
    "same_day_prior_amount_to_payee": "0.00",
    "payee_type": "first_party",
    "payee_age_days": 400,
    "contact_change_on_record": False,
    "days_since_contact_change": None,
    "account_restricted": False,
    "exploitation_concern": False,
    "method": "ach",
}


# ---------------------------------------------------------------- schemas (OpenAPI)

AMOUNT_PATTERN = r"^-?[0-9]+(\.[0-9]{1,2})?$"
FIELD_NOTES: dict[str, str] = {
    "request_id": "For the audit record. Missing or empty: 422.",
    "business_date": "YYYY-MM-DD; days are counted to this date. Missing or not a real date: 422.",
    "amount": "Dollars as a string, at most 2 decimals, more than 0.00. Otherwise HLD-DATA (A5).",
    "same_day_prior_amount_to_payee": ("Earlier requests to this payee today, same format, 0.00 or more; "
                                       "\"0.00\" = none (A3). Missing: HLD-DATA."),
    "payee_type": "first_party or third_party, exactly. Anything else: HLD-DATA (A5).",
    "payee_age_days": "Whole days since the payee was added; 0 = added today or a one-time payee.",
    "contact_change_on_record": "false = no contact change on record, so row 5 doesn't apply (A2).",
    "days_since_contact_change": "Whole days when a change is on record; null if none (A2). Key required.",
    "account_restricted": "A legal hold, deceased flag or freeze is on the account.",
    "exploitation_concern": "Staff have recorded a concern of financial exploitation.",
    "method": "wire, ach or check, exactly. Anything else: HLD-DATA (A5).",
}

class DisbursementRequest(BaseModel):
    """One disbursement request. Every field is required; no other field is allowed."""

    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [EXAMPLE_REQUEST]})

    request_id: str = Field(min_length=1, description=FIELD_NOTES["request_id"])
    business_date: date = Field(description=FIELD_NOTES["business_date"])
    amount: str = Field(pattern=AMOUNT_PATTERN, description=FIELD_NOTES["amount"])
    same_day_prior_amount_to_payee: str = Field(pattern=AMOUNT_PATTERN,
                                                description=FIELD_NOTES["same_day_prior_amount_to_payee"])
    payee_type: Literal["first_party", "third_party"] = Field(description=FIELD_NOTES["payee_type"])
    payee_age_days: int = Field(ge=0, description=FIELD_NOTES["payee_age_days"])
    contact_change_on_record: bool = Field(description=FIELD_NOTES["contact_change_on_record"])
    days_since_contact_change: int | None = Field(ge=0, description=FIELD_NOTES["days_since_contact_change"])
    account_restricted: bool = Field(description=FIELD_NOTES["account_restricted"])
    exploitation_concern: bool = Field(description=FIELD_NOTES["exploitation_concern"])
    method: Literal["wire", "ach", "check"] = Field(description=FIELD_NOTES["method"])


class Procedure(BaseModel):
    id: str
    version: str


class DataProblem(BaseModel):
    field: str
    problem: str


class Decision(BaseModel):
    route: Route
    reason_code: ReasonCode
    matched_row: int | Literal["data_check"] = Field(
        description="1-7, or \"data_check\" (the step before row 1)")
    explanation: str
    data_problems: list[DataProblem] = Field(description="Empty unless the reason code is HLD-DATA")
    procedure: Procedure
    model_version: str = Field(description="mv- + 12 hex of sha256 over the model's canonical JSON")
    inputs_used: dict[str, Any] = Field(
        description="Inputs as used (amounts to 2 places) plus combined_amount")


class RequestErrorItem(BaseModel):
    loc: list[str] = Field(description='["body", "<field>"], or ["body"] for the body as a whole')
    msg: str
    type: Literal["unknown_field", "invalid_request_field", "not_an_object", "json_invalid"]


class RequestErrorResponse(BaseModel):
    detail: list[RequestErrorItem]


class RuleSummary(BaseModel):
    id: str
    name: str
    procedure: Procedure
    model_version: str
    rows: int
    href: str


class ProcedureDetails(Procedure):
    title: str
    status: str
    date: str
    author: str
    business_owner: str
    document: str
    synthetic: bool


class DataCheckRule(BaseModel):
    field: str
    rule: str
    assumptions: list[str]


class Step(BaseModel):
    step: int
    id: str
    label: str
    description: str
    route: Route
    route_label: str
    reason_code: ReasonCode
    checks: list[DataCheckRule]


class Column(BaseModel):
    id: str
    field: str
    label: str


class Condition(BaseModel):
    field: str
    label: str
    cell: str = Field(description="The cell as written in the GoRules model")
    text: str = Field(description="The cell in plain English")


class Row(BaseModel):
    row: int
    conditions: list[Condition]
    when: str
    route: Route
    route_label: str
    reason_code: ReasonCode
    description: str


class Parameter(BaseModel):
    name: str
    value: str
    unit: Literal["USD", "days"]
    display: str
    used_in_rows: list[int]


class Assumption(BaseModel):
    id: str
    statement: str
    open_question: str
    where: str


class ProcedureTable(BaseModel):
    source: str = Field(description="The procedure document the table is read from")
    columns: list[str]
    rows: list[list[str]] = Field(description="One list of cells per row, as written; \"\" is a blank cell")


class RuleView(BaseModel):
    id: str
    name: str
    procedure: ProcedureDetails
    model_version: str
    model_file: str
    hit_policy: str
    steps: list[Step] = Field(description="The data check: the step before row 1")
    columns: list[Column]
    rows: list[Row]
    parameters: list[Parameter]
    assumptions: list[Assumption]
    procedure_table: ProcedureTable = Field(
        description="The routing decision table exactly as written in the procedure (for display)")


class TestCaseResult(BaseModel):
    id: str
    title: str
    inputs: dict[str, Any]
    expected: dict[str, Any]
    actual: dict[str, Any]
    passed: bool
    explanation: str


class TestSuite(BaseModel):
    file: str
    present: bool
    golden: bool
    source: str | None
    note: str | None
    cases: list[TestCaseResult]


class TestSummary(BaseModel):
    total: int
    passed: int
    failed: int
    golden_present: bool


class TestReport(BaseModel):
    summary: TestSummary
    procedure: Procedure
    model_version: str
    suites: list[TestSuite]


class LegacyOutput(BaseModel):
    route: str | None
    reason_code: str | None


class EngineOutput(LegacyOutput):
    matched_row: int | Literal["data_check"] | None
    explanation: str


class Difference(BaseModel):
    field: str
    legacy: str | None
    engine: str | None


class ComparisonCase(BaseModel):
    id: str
    title: str
    inputs: dict[str, Any]
    legacy: LegacyOutput
    engine: EngineOutput
    differences: list[Difference]
    match: bool


class ComparisonSummary(BaseModel):
    cases: int
    matching: int
    differing: int


class ComparisonReport(BaseModel):
    mock: bool = Field(description="true while the legacy side is the hand-written MOCK file (until DF5)")
    label: str
    legacy_source: str
    procedure: Procedure
    model_version: str
    compared_fields: list[str]
    summary: ComparisonSummary
    cases: list[ComparisonCase]


# ---------------------------------------------------------------- the procedure's own table

PROCEDURE_TABLE_HEADING = "## Routing decision table"


def procedure_table(path: Path | None = None) -> dict[str, Any]:
    """The routing decision table exactly as written in the procedure's Markdown copy (DF3, D66).

    For display only: the rule model is what decides. A test checks that each row's route and reason code
    here equal the model's, so the two can't drift apart silently.
    """
    path = path or (REPO_ROOT / E.PROCEDURE_DETAILS["document"])
    text = path.read_text(encoding="utf-8")
    if PROCEDURE_TABLE_HEADING not in text:
        raise ValueError(f"{path}: no '{PROCEDURE_TABLE_HEADING}' section")
    section = text.split(PROCEDURE_TABLE_HEADING, 1)[1].split("\n## ", 1)[0]
    lines = [ln.strip() for ln in section.splitlines() if ln.strip().startswith("|")]
    if len(lines) < 3 or not re.fullmatch(r"\|[\s:|-]+\|", lines[1]):
        raise ValueError(f"{path}: the routing decision table is not a Markdown table")

    def cells(line: str) -> list[str]:
        return [c.strip().replace("\\$", "$") for c in line.strip("|").split("|")]

    columns, rows = cells(lines[0]), [cells(ln) for ln in lines[2:]]
    if columns[0] != "Row" or columns[-2:] != ["Route", "Reason code"]:
        raise ValueError(f"{path}: unexpected columns {columns}")
    if [r[0] for r in rows] != [str(n) for n in range(1, 8)] or any(len(r) != len(columns) for r in rows):
        raise ValueError(f"{path}: expected rows 1 to 7 with {len(columns)} cells each")
    return {"source": E.PROCEDURE_DETAILS["document"], "columns": columns, "rows": rows}


# ---------------------------------------------------------------- endpoints

def _request_error(items: list[dict[str, Any]]) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": items})


def _error_items(exc: E.RequestError) -> list[dict[str, Any]]:
    items = []
    for p in exc.problems:
        if p["field"] == "(request)":
            items.append({"loc": ["body"], "msg": p["problem"], "type": "not_an_object"})
        else:
            kind = "unknown_field" if p["problem"].startswith("unknown field") else "invalid_request_field"
            items.append({"loc": ["body", p["field"]], "msg": p["problem"], "type": kind})
    return items


@router.post(
    "/decisions/disbursement-routing/evaluate",
    response_model=Decision,
    summary="Route one disbursement request",
    description=("Runs the data check, then the 7-row table (first match wins). A missing or unreadable fact "
                 "is a normal 200 decision: HOLD / HLD-DATA. A request error gives 422. Every decision is "
                 "appended to the (demo-only) audit log."),
    responses={422: {"model": RequestErrorResponse, "description": "Request error: not routed, not logged"}},
    openapi_extra={"requestBody": {"required": True, "content": {"application/json": {
        "schema": {"$ref": "#/components/schemas/DisbursementRequest"}}}}},
)
async def evaluate(request: Request) -> Any:
    try:
        body = E.loads_request(await request.body())
    except ValueError as exc:  # invalid JSON, bad UTF-8, NaN or Infinity, or a number it can't read (D70)
        return _request_error([{"loc": ["body"], "msg": f"not valid JSON ({exc})", "type": "json_invalid"}])
    try:
        decision = E.decide(body)
    except E.RequestError as exc:
        return _request_error(_error_items(exc))
    decision_audit.record(decision)
    return decision


@router.get("/rules", response_model=list[RuleSummary], summary="List the rules")
def list_rules() -> Any:
    model = E.load_model()
    return [{"id": "disbursement-routing", "name": "Disbursement review routing", "procedure": E.PROCEDURE,
             "model_version": model.version, "rows": 7, "href": "/api/v1/rules/disbursement-routing"}]


@router.get("/rules/disbursement-routing", response_model=RuleView,
            summary="The rule: data check, 7 rows, parameters, assumptions, procedure, model version")
def get_rule() -> Any:
    return {**E.describe_rule(), "procedure_table": procedure_table()}


@router.post("/rules/disbursement-routing/tests", response_model=TestReport,
             summary="Run the boundary tests and the golden tests (when present)")
def run_tests() -> Any:
    return decision_tests.run_all()


@router.get("/comparisons/disbursement-routing", response_model=ComparisonReport,
            summary="Legacy versus rules engine, case by case (legacy side is MOCK until DF5)")
def get_comparison() -> Any:
    return decision_compare.compare_all()
