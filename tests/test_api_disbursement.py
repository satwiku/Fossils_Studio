"""DF2: the disbursement routing API (FastAPI TestClient), audit log, comparison and contract doc."""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from scripts import decision_audit, decision_compare
from scripts import decision_engine as E
from scripts.settings import REPO_ROOT
from studio.api import main as api_main
from studio.api.disbursement import EXAMPLE_REQUEST

EVALUATE = "/api/v1/decisions/disbursement-routing/evaluate"
CONTRACT = REPO_ROOT / "docs" / "disbursement" / "api-contract-v0.md"
PROCEDURE_MD = REPO_ROOT / "docs" / "disbursement" / "DISB-ROUTE-001-procedure-v0.1.md"


TEST_SECRET = "test-secret-for-pytest-only-0123456789abcdef"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """A client signed in as a mock user (DF3: every endpoint except sign-in needs a token)."""
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspace"))  # the audit log goes here
    monkeypatch.setenv("STUDIO_JWT_SECRET", TEST_SECRET)
    c = TestClient(api_main.app)
    token = c.post("/api/v1/auth/login", json={"username": "viewer1"}).json()["access_token"]
    c.headers["Authorization"] = f"Bearer {token}"
    return c


def audit_lines() -> list[str]:
    path = decision_audit.audit_path()
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def req(**changes: Any) -> dict[str, Any]:
    body = dict(EXAMPLE_REQUEST)
    for key, value in changes.items():
        if value is ...:
            body.pop(key)
        else:
            body[key] = value
    return body


# ---------------------------------------------------------------- evaluate

def test_evaluate_straight_through_and_audit(client: TestClient) -> None:
    r = client.post(EVALUATE, json=req())
    assert r.status_code == 200
    d = r.json()
    assert (d["route"], d["reason_code"], d["matched_row"]) == ("STRAIGHT_THROUGH", "STP", 7)
    assert d == E.decide(req())  # the API adds nothing and drops nothing
    [line] = audit_lines()
    entry = json.loads(line)
    assert set(entry) == {"timestamp", "request_id", "inputs_used", "outputs", "procedure", "model_version"}
    assert entry["request_id"] == "SYN-0001" and entry["inputs_used"] == d["inputs_used"]
    assert entry["outputs"] == {k: d[k] for k in decision_audit.OUTPUT_FIELDS}
    assert entry["procedure"] == E.PROCEDURE and entry["model_version"] == d["model_version"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", entry["timestamp"])


def test_hld_data_is_a_normal_200_decision(client: TestClient) -> None:
    r = client.post(EVALUATE, json=req(amount="50,000.00", method=..., request_id="SYN-0002"))
    assert r.status_code == 200
    d = r.json()
    assert (d["route"], d["reason_code"], d["matched_row"]) == ("HOLD", "HLD-DATA", "data_check")
    assert [p["field"] for p in d["data_problems"]] == ["amount", "method"]
    assert json.loads(audit_lines()[0])["outputs"]["reason_code"] == "HLD-DATA"


def test_audit_log_is_append_only(client: TestClient) -> None:
    client.post(EVALUATE, json=req(request_id="SYN-A"))
    first = audit_lines()
    client.post(EVALUATE, json=req(request_id="SYN-B", amount="300000.00"))
    lines = audit_lines()
    assert lines[:1] == first and len(lines) == 2
    assert [json.loads(x)["request_id"] for x in lines] == ["SYN-A", "SYN-B"]


@pytest.mark.parametrize(("body", "loc", "kind"), [
    (req(disbursement_type="journal"), ["body", "disbursement_type"], "unknown_field"),
    (req(callback_outcome="failed"), ["body", "callback_outcome"], "unknown_field"),
    (req(request_id=...), ["body", "request_id"], "invalid_request_field"),
    (req(request_id="  "), ["body", "request_id"], "invalid_request_field"),
    (req(business_date="18/12/2026"), ["body", "business_date"], "invalid_request_field"),
    (req(business_date="2026-02-30"), ["body", "business_date"], "invalid_request_field"),
    ([1, 2, 3], ["body"], "not_an_object"),
])
def test_request_errors_are_422_naming_the_field_and_not_logged(client: TestClient, body: Any,
                                                                loc: list, kind: str) -> None:
    r = client.post(EVALUATE, json=body)
    assert r.status_code == 422
    [item] = r.json()["detail"]
    assert item["loc"] == loc and item["type"] == kind and item["msg"]
    assert audit_lines() == []


def test_invalid_json_is_422(client: TestClient) -> None:
    r = client.post(EVALUATE, content=b"{not json", headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and r.json()["detail"][0]["type"] == "json_invalid"
    assert audit_lines() == []


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "1e999", "-1e999", "9" * 5000])
def test_numbers_strict_json_cannot_hold_are_422_not_a_crash(client: TestClient, value: str) -> None:
    """Python's json reads NaN and Infinity, turns 1e999 into infinity, and fails on integers over 4300
    digits. Each is a 422 (D70): before, NaN reached the audit log as invalid JSON and the long
    integer gave a 500."""
    body = json.dumps(req())
    assert '"payee_age_days": 400' in body
    body = body.replace('"payee_age_days": 400', f'"payee_age_days": {value}')
    r = client.post(EVALUATE, content=body.encode(), headers={"Content-Type": "application/json"})
    assert r.status_code == 422
    [item] = r.json()["detail"]
    assert item["loc"] == ["body"] and item["type"] == "json_invalid" and "not valid JSON" in item["msg"]
    assert audit_lines() == []


@pytest.mark.parametrize(("old", "new"), [
    (b'"SYN-0001"', b'"\\ud800"'),                       # escaped lone surrogate in a value
    (b'"SYN-0001"', b'"SYN-\\udfff-0001"'),
    (b'"ach"', b'"\xed\xa0\x80"'),                        # the same as raw bytes (json reads them)
    (b'"request_id"', b'"\\ud800": 1, "request_id"'),     # in a key
])
def test_lone_surrogates_are_422_not_a_crash(client: TestClient, old: bytes, new: bytes) -> None:
    """Python's json reads a lone surrogate into a str that can't be written as UTF-8, so the response
    and the audit line used to fail with a 500 (D70)."""
    body = json.dumps(req()).encode()
    assert body.count(old) == 1
    r = client.post(EVALUATE, content=body.replace(old, new), headers={"Content-Type": "application/json"})
    assert r.status_code == 422
    [item] = r.json()["detail"]
    assert item["type"] == "json_invalid" and "surrogate" in item["msg"]
    assert audit_lines() == []


def _nested_in_method(lists: int) -> bytes:
    body = json.dumps(req())
    assert body.count('"ach"') == 1
    return body.replace('"ach"', "[" * lists + "]" * lists).encode()


@pytest.mark.parametrize("raw", [
    b"[" * 100_000 + b"]" * 100_000,                    # deeper than the parser can read
    b'{"a":' * 100_000 + b"1" + b"}" * 100_000,
    _nested_in_method(5000),
    _nested_in_method(300),                             # parsed, but the response couldn't be written
    _nested_in_method(E.MAX_JSON_DEPTH),                # the request object + 64 lists = 65 levels
], ids=["array-100k", "object-100k", "field-5000", "field-300", "field-limit+1"])
def test_deep_nesting_is_422_not_a_crash(client: TestClient, raw: bytes) -> None:
    """Deep nesting used to give a 500: RecursionError in the parser above ~1000 levels, and from 256
    levels inside a field, pydantic's serialization depth limit when writing the response (D70)."""
    r = client.post(EVALUATE, content=raw, headers={"Content-Type": "application/json"})
    assert r.status_code == 422
    [item] = r.json()["detail"]
    assert item["type"] == "json_invalid" and "nested more than 64 levels" in item["msg"]
    assert audit_lines() == []


def test_nesting_at_the_limit_is_still_a_normal_hld_data_decision(client: TestClient) -> None:
    r = client.post(EVALUATE, content=_nested_in_method(E.MAX_JSON_DEPTH - 1),
                    headers={"Content-Type": "application/json"})
    assert r.status_code == 200 and r.json()["reason_code"] == "HLD-DATA"
    assert len(audit_lines()) == 1


def test_a_surrogate_pair_is_ordinary_text(client: TestClient) -> None:
    body = json.dumps(req(request_id="SYN-X")).replace("SYN-X", "SYN-\\ud83d\\ude00")
    r = client.post(EVALUATE, content=body.encode(), headers={"Content-Type": "application/json"})
    assert r.status_code == 200 and r.json()["inputs_used"]["request_id"] == "SYN-\U0001F600"
    assert len(audit_lines()) == 1


def test_long_integer_under_the_limit_is_still_a_normal_hld_data_decision(client: TestClient) -> None:
    r = client.post(EVALUATE, json=req(payee_age_days=int("9" * 4300)))
    assert r.status_code == 200 and r.json()["reason_code"] == "HLD-DATA"
    assert len(audit_lines()) == 1


def test_several_request_errors_are_all_reported(client: TestClient) -> None:
    r = client.post(EVALUATE, json=req(disbursement_type="x", override="y", business_date="nope"))
    assert [i["loc"][-1] for i in r.json()["detail"]] == ["disbursement_type", "override", "business_date"]


# ---------------------------------------------------------------- rules, tests, comparison

def test_rules_list(client: TestClient) -> None:
    [rule] = client.get("/api/v1/rules").json()
    assert rule["id"] == "disbursement-routing" and rule["rows"] == 7
    assert rule["model_version"] == E.load_model().version
    assert client.get(rule["href"]).status_code == 200


def test_rule_view_has_everything_the_rule_view_needs(client: TestClient) -> None:
    v = client.get("/api/v1/rules/disbursement-routing").json()
    [step] = v["steps"]
    assert (step["step"], step["id"], step["reason_code"]) == (0, "data_check", "HLD-DATA")
    assert "before row 1" in step["label"]
    assert [c["field"] for c in step["checks"]] == list(E.FACT_FIELDS)
    assert [r["row"] for r in v["rows"]] == list(range(1, 8))
    assert [r["reason_code"] for r in v["rows"]] == [
        "HLD-RESTRICT", "HLD-EXPLOIT", "SUP-LARGE", "SUP-NEWPAYEE", "CBK-CONTACT", "CBK-3P-WIRE", "STP"]
    assert v["rows"][2]["when"] == "Amount, combined (USD): $250,000.00 or more"
    assert v["rows"][4]["when"] == ("Contact change on record: Yes and Days since contact change: "
                                    "15 days or fewer")
    assert v["rows"][6]["conditions"] == []
    params = {p["name"]: p for p in v["parameters"]}
    assert params["new_payee_age_days"] == {"name": "new_payee_age_days", "value": "30", "unit": "days",
                                            "display": "30 days", "used_in_rows": [4]}
    assert params["large_amount"]["display"] == "$250,000.00"
    assert [a["id"] for a in v["assumptions"]] == [f"A{n}" for n in range(1, 8)]
    assert v["model_version"] == E.load_model().version and v["hit_policy"] == "first"
    assert v["model_file"] == "decision/models/disbursement_routing.jdm.json"


def test_procedure_table_is_as_written_and_agrees_with_the_model(client: TestClient) -> None:
    v = client.get("/api/v1/rules/disbursement-routing").json()
    t = v["procedure_table"]
    assert t["source"] == E.PROCEDURE_DETAILS["document"]
    assert t["columns"] == ["Row", "Account restriction", "Exploitation concern", "Amount (USD)",
                            "Payee type", "Payee age (days)", "Days since contact change", "Method", "Route",
                            "Reason code"]
    assert [r[0] for r in t["rows"]] == [str(n) for n in range(1, 8)]
    for cells, row in zip(t["rows"], v["rows"], strict=True):  # display copy and model can't drift apart
        assert (cells[-2], cells[-1]) == (row["route_label"], row["reason_code"]), cells[0]
    assert t["rows"][3][3:6] == ["50,000.00 or more", "Third party", "Under 30"]
    assert t["rows"][6][1:8] == [""] * 7
    text = PROCEDURE_MD.read_text(encoding="utf-8")
    for cells in t["rows"]:  # each row, cell for cell, is a row of the document's table
        assert re.search(r"^\|\s*" + r"\s*\|\s*".join(re.escape(c) for c in cells) + r"\s*\|$", text, re.M)


def test_procedure_table_refuses_a_document_without_the_table(tmp_path: Path) -> None:
    from studio.api.disbursement import procedure_table
    doc = tmp_path / "p.md"
    doc.write_text("# Procedure\n\n## Routing decision table\n\nNo table here.\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not a Markdown table"):
        procedure_table(doc)
    doc.write_text("# Procedure\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no '## Routing decision table'"):
        procedure_table(doc)


def test_procedure_details_match_the_procedure_document() -> None:
    text = PROCEDURE_MD.read_text(encoding="utf-8")
    d = E.PROCEDURE_DETAILS
    assert text.splitlines()[2].startswith(f"# {d['title']}")
    assert "Dec 16, 2026" in text and d["date"] == "2026-12-16"
    for label, key in (("Procedure author", "author"), ("Business owner", "business_owner")):
        assert re.search(rf"\|\s*{label}\s*\|\s*{re.escape(d[key])}\s*\|", text), label
    assert (REPO_ROOT / d["document"]).exists() and d["status"] == "draft" and d["synthetic"] is True


def test_tests_endpoint(client: TestClient) -> None:
    r = client.post("/api/v1/rules/disbursement-routing/tests")
    assert r.status_code == 200
    report = r.json()
    boundary, golden = report["suites"]
    n = len(boundary["cases"]) + len(golden["cases"])
    assert report["summary"] == {"total": n, "passed": n, "failed": 0, "golden_present": True}
    assert boundary["golden"] is False and boundary["source"] == "fossils-team"
    # the Business SME's golden tests (D68), through the same runner and in the same case shape
    assert (golden["file"], golden["present"], golden["golden"], golden["note"]) == \
        ("disbursement-golden.json", True, True, None)
    assert "added Dec 21 by the Business SME" in golden["source"]
    assert [c["id"] for c in golden["cases"]] == [f"GT-{i:02d}" for i in range(1, 12)]
    for case in (boundary["cases"][0], golden["cases"][0]):
        assert set(case) == {"id", "title", "inputs", "expected", "actual", "passed", "explanation"}
    assert audit_lines() == []  # test runs are not decisions


def test_comparison_endpoint(client: TestClient) -> None:
    report = client.get("/api/v1/comparisons/disbursement-routing").json()
    mock = json.loads(decision_compare.LEGACY_FILE.read_text(encoding="utf-8"))
    assert report["mock"] is True and "MOCK" in report["label"] and "MOCK" in report["legacy_source"]
    assert report["compared_fields"] == ["route", "reason_code"]
    differing = [c["id"] for c in report["cases"] if not c["match"]]
    assert differing == mock["differences_on_purpose"] == ["C-03", "C-06", "C-09"]
    assert report["summary"] == {"cases": 10, "matching": 7, "differing": 3}
    for case in report["cases"]:  # the engine side is live
        live = E.decide(case["inputs"])
        assert case["engine"]["reason_code"] == live["reason_code"]
        assert case["engine"]["matched_row"] == live["matched_row"]
        assert case["match"] == (case["differences"] == [])
    c09 = next(c for c in report["cases"] if c["id"] == "C-09")
    assert c09["differences"] == [{"field": "reason_code", "legacy": "HLD-EXPLOIT", "engine": "HLD-RESTRICT"}]
    assert audit_lines() == []


def test_mock_file_is_labelled_and_stable_json() -> None:
    from scripts import jsonio
    text = decision_compare.LEGACY_FILE.read_text(encoding="utf-8")
    data = json.loads(text)
    assert text == jsonio.dumps(data)
    assert data["mock"] is True and data["label"].startswith("MOCK")
    assert "NOT output of the Legacy engineer's" in data["label"]
    assert all(c["inputs"]["request_id"].startswith("SYN-MOCK-") for c in data["cases"])


def test_comparison_file_is_checked(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    case = {"id": "C-1", "title": "t", "inputs": {}, "legacy": {"route": "HOLD"}}
    bad.write_text(json.dumps({"mock": True, "label": "MOCK", "legacy_source": "x", "cases": [case]}))
    with pytest.raises(ValueError, match="legacy.reason_code"):
        decision_compare.load_legacy(bad)


# ---------------------------------------------------------------- server settings

def test_cors_allows_only_the_ui_dev_server(client: TestClient) -> None:
    pre = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}
    ok = client.options(EVALUATE, headers={"Origin": "http://localhost:5173", **pre})
    assert ok.status_code == 200 and ok.headers["access-control-allow-origin"] == "http://localhost:5173"
    other = client.options(EVALUATE, headers={"Origin": "http://evil.example", **pre})
    assert "access-control-allow-origin" not in other.headers
    get = client.get("/api/v1/rules", headers={"Origin": "http://127.0.0.1:5173"})
    assert "access-control-allow-origin" not in get.headers


def test_binds_to_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn
    seen: dict[str, Any] = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw, app=app))
    assert api_main.main(["--port", "8123"]) == 0
    assert seen == {"app": "studio.api.main:app", "host": "127.0.0.1", "port": 8123, "reload": False}


def test_every_path_is_under_api_v1(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    assert paths and all(p.startswith("/api/v1/") for p in paths)


@pytest.mark.parametrize("tail", ["0", "-3", "x"])
def test_audit_cli_refuses_a_tail_below_1(tail: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture) -> None:
    """`--tail 0` used to print the whole log (`entries[-0:]`) and `--tail -3` all but 3 (D70)."""
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspace"))
    with pytest.raises(SystemExit) as stop:
        decision_audit.main(["--tail", tail])
    assert stop.value.code == 2
    assert "a whole number, 1 or more" in capsys.readouterr().err


def test_audit_cli_shows_the_latest_entries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                            capsys: pytest.CaptureFixture) -> None:
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspace"))
    for request_id in ("SYN-A", "SYN-B", "SYN-C"):
        decision_audit.record(E.decide(req(request_id=request_id)))
    assert decision_audit.main(["--tail", "2"]) == 0
    out = capsys.readouterr().out
    assert "3 entries" in out and "SYN-A" not in out and "SYN-B" in out and "SYN-C" in out


def test_audit_entry_timestamp_is_utc() -> None:
    entry = decision_audit.entry_for(E.decide(req()), now=datetime(2026, 12, 18, 9, 30, tzinfo=UTC))
    assert entry["timestamp"] == "2026-12-18T09:30:00.000Z"


# ---------------------------------------------------------------- the contract doc matches the OpenAPI

def _section(text: str, heading: str) -> str:
    return text.split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]


def _table_names(section: str) -> list[str]:
    return re.findall(r"^\| `([a-z_]+)` \|", section, flags=re.M)


def test_contract_doc_matches_openapi(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    text = CONTRACT.read_text(encoding="utf-8")
    documented = set(re.findall(r"^### `(GET|POST) (/api/v1/\S+)`", text, flags=re.M))
    served = {(m.upper(), p) for p, ms in spec["paths"].items() for m in ms}
    assert documented == served

    schemas = spec["components"]["schemas"]
    request_fields = _table_names(_section(text, "Request fields"))
    assert request_fields == list(schemas["DisbursementRequest"]["properties"]) == list(E.REQUEST_FIELDS)
    assert _table_names(_section(text, "Decision fields")) == list(schemas["Decision"]["properties"])

    decision_section = _section(text, "Decision fields")
    for enum_field in ("route", "reason_code"):
        values = schemas["Decision"]["properties"][enum_field]["enum"]
        row = next(line for line in decision_section.splitlines() if line.startswith(f"| `{enum_field}` |"))
        assert re.findall(r"`([A-Z0-9_-]+)`", row) == values, enum_field
    error_types = schemas["RequestErrorItem"]["properties"]["type"]["enum"]
    documented_types = re.findall(r"^\| `([a-z_]+)` \|", _section(text, "Request errors"), flags=re.M)
    assert documented_types[1:] == error_types and documented_types[0] == "type"  # [0] is the header

    responses = spec["paths"][EVALUATE]["post"]["responses"]
    assert set(responses) == {"200", "401", "422"}  # 401: not signed in (DF3)
    assert spec["paths"][EVALUATE]["post"]["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/DisbursementRequest"}
    for path, methods in spec["paths"].items():
        for method in methods:
            assert path in text, f"{method.upper()} {path} is not in the contract doc"


def test_contract_doc_examples_are_real(client: TestClient) -> None:
    """The first request example in the doc is the OpenAPI example, and gives the documented response."""
    text = CONTRACT.read_text(encoding="utf-8")
    blocks = re.findall(r"```json\n(.*?)```", text, flags=re.S)
    request, response = json.loads(blocks[0]), json.loads(blocks[1])
    assert request == EXAMPLE_REQUEST
    assert client.post(EVALUATE, json=request).json() == response
