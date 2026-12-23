"""Disbursement routing engine (DF1): data-driven cases, output contract, rule model, CLI, ZEN findings."""
from __future__ import annotations

import copy
import json
import re
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
import zen
from model_checks import structure_problems

from scripts import decision_engine as E
from scripts import decision_tests as T
from scripts.settings import REPO_ROOT

GOLDEN_DIR = REPO_ROOT / "decision" / "golden"
BOUNDARY = GOLDEN_DIR / "boundary_tests.yaml"
GOLDEN = REPO_ROOT / "answer-keys" / "disbursement-golden.json"  # the Business SME's 11 golden tests (D68)
PROCEDURE_MD = REPO_ROOT / "docs" / "disbursement" / "DISB-ROUTE-001-procedure-v0.1.md"


# ---------------------------------------------------------------- data-driven cases

def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _cases() -> list:
    boundary = _load(BOUNDARY)
    params = [pytest.param(boundary["base"], c, id=f"boundary:{c['id']}") for c in boundary["cases"]]
    # the golden cases through the mapping (the Business SME's seven inputs -> the 11-field request), no base
    params += [pytest.param(None, c, id=f"golden:{c['id']}") for c in T.load_suite(GOLDEN)["cases"]]
    return params


@pytest.mark.parametrize(("base", "case"), _cases())
def test_case(base: dict | None, case: dict) -> None:
    """Each case through the shared runner (scripts/decision_tests.py), as the API and mutations use it."""
    result = T.run_case(case, base)
    assert result["passed"], f"expected {result['expected']}, got {result['actual']}: {result['explanation']}"


def test_runner_report() -> None:
    assert T.GOLDEN_FILE == GOLDEN
    report = T.run_all()
    n = len(_load(BOUNDARY)["cases"]) + 11
    assert report["summary"] == {"total": n, "passed": n, "failed": 0, "golden_present": True}
    boundary, golden = report["suites"]
    assert (boundary["file"], boundary["golden"]) == ("boundary_tests.yaml", False)
    assert (golden["file"], golden["golden"], golden["present"]) == ("disbursement-golden.json", True, True)
    assert [c["id"] for c in golden["cases"]] == [f"GT-{n:02d}" for n in range(1, 12)]
    assert all(c["passed"] for c in golden["cases"])
    assert T.main([]) == 0


def test_runner_marks_a_wrong_expectation_as_failed() -> None:
    case = {"id": "X", "title": "wrong on purpose", "inputs": {"amount": "250000.00"},
            "expect": {"route": "STRAIGHT_THROUGH", "reason_code": "STP", "matched_row": 7}}
    result = T.run_case(case, _load(BOUNDARY)["base"])
    assert result["passed"] is False and result["actual"]["reason_code"] == "SUP-LARGE"
    err = T.run_case({"id": "Y", "inputs": {"x": 1}, "expect": {"route": "HOLD", "reason_code": "HLD-DATA",
                                                                    "matched_row": "data_check"}}, {})
    assert err["passed"] is False and "request_error" in err["actual"]


def test_boundary_file_is_marked_as_ours() -> None:
    data = _load(BOUNDARY)
    assert data["golden"] is False and data["source"] == "fossils-team"
    assert data["procedure"] == E.PROCEDURE
    assert "NOT GOLDEN" in BOUNDARY.read_text(encoding="utf-8").splitlines()[0]


def test_boundary_file_covers_the_plan_list() -> None:
    """PLAN.md DF1 'Must include' list, plus every route, reason code and row."""
    cases = _load(BOUNDARY)["cases"]
    amounts = {c.get("inputs", {}).get("amount") for c in cases}
    assert {"9999.99", "10000.00", "49999.99", "50000.00", "249999.99", "250000.00"} <= amounts
    ages = {c.get("inputs", {}).get("payee_age_days") for c in cases}
    assert {29, 30} <= ages
    days = {c.get("inputs", {}).get("days_since_contact_change") for c in cases}
    assert {15, 16} <= days
    removed = {f for c in cases for f in c.get("remove", [])}
    assert set(E.FACT_FIELDS) <= removed
    expected_rows = {c["expect"].get("matched_row") for c in cases}
    assert {1, 2, 3, 4, 5, 6, 7, "data_check"} <= expected_rows


# ---------------------------------------------------------------- golden tests (the Business SME's, D68)

GT01 = {"id": "GT-01", "title": "A restriction holds the payment even when row 3 would also match",
        "procedure_row": "Row 1", "expected_route": "HOLD", "expected_reason_code": "HLD-RESTRICT",
        "expected_row": 1,
        "inputs": {"account_restricted": True, "exploitation_concern": False, "amount": "300000.00",
                   "payee_type": "first_party", "payee_age_days": 365, "days_since_contact_change": None,
                   "method": "wire"}}


def _raw_golden() -> dict:
    return json.loads(GOLDEN.read_text(encoding="utf-8"), parse_float=Decimal)


def test_golden_file_is_in_rachnas_format() -> None:
    text = GOLDEN.read_text(encoding="utf-8")
    data = _raw_golden()
    assert set(data) == {"source", "golden", "procedure", "cases"}
    assert data["golden"] is True and data["procedure"] == E.PROCEDURE
    for words in ("DISB-ROUTE-001-procedure-v0.1", "Disbursement routing golden tests",
                  "added Dec 21 by the Business SME"):
        assert words in data["source"]
    assert [c["id"] for c in data["cases"]] == [f"GT-{n:02d}" for n in range(1, 12)]
    for case in data["cases"]:
        # the seven golden input names, nothing else
        assert list(case["inputs"]) == sorted(T.GOLDEN_INPUTS), case["id"]
        amount = case["inputs"]["amount"]  # a string with 2 decimals and no commas, or null (missing)
        assert amount is None or re.fullmatch(r"[0-9]+\.[0-9]{2}", amount), case["id"]
        assert not any(isinstance(v, Decimal) for v in case["inputs"].values()), case["id"]  # no JSON floats
    assert text == json.dumps(json.loads(text), sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def test_golden_mapping_to_the_request_contract() -> None:
    case = T.golden_case(GT01)
    assert case == {
        "id": "GT-01", "title": GT01["title"], "procedure_row": "Row 1",
        "inputs": {"request_id": "GT-01", "business_date": "2026-12-21", "amount": "300000.00",
                   "same_day_prior_amount_to_payee": "0.00", "payee_type": "first_party",
                   "payee_age_days": 365, "contact_change_on_record": False,
                   "days_since_contact_change": None, "account_restricted": True,
                   "exploitation_concern": False, "method": "wire"},
        "expect": {"route": "HOLD", "reason_code": "HLD-RESTRICT", "matched_row": 1, "data_problems": []}}
    cases = {c["id"]: c for c in T.load_suite(GOLDEN)["cases"]}
    assert all(list(c["inputs"]) == list(E.REQUEST_FIELDS) for c in cases.values())
    # a number of days is a contact change on record; null days is none on record (A2, D68)
    assert (cases["GT-03"]["inputs"]["contact_change_on_record"],
            cases["GT-03"]["inputs"]["days_since_contact_change"]) == (True, 3)
    # any other null is missing: sent as null, so the data check names it
    assert cases["GT-11"]["inputs"]["amount"] is None
    assert cases["GT-11"]["expect"] == {"route": "HOLD", "reason_code": "HLD-DATA",
                                        "matched_row": "data_check", "data_problems": ["amount"]}
    result = T.run_case(cases["GT-11"], None)
    assert result["passed"] and result["actual"]["data_problems"] == ["amount"]
    # a JSON number is read as Decimal (never a float) and written with 2 decimals
    assert T.golden_request("X", {**GT01["inputs"], "amount": Decimal("300000.0")})["amount"] == "300000.00"
    assert T.golden_request("X", {**GT01["inputs"], "amount": 500})["amount"] == "500.00"


@pytest.mark.parametrize(("change", "where"), [
    ({"inputs": {"payee_type": "First party"}}, "inputs.payee_type"),
    ({"inputs": {"method": "WIRE"}}, "inputs.method"),
    ({"inputs": {"amount": "300,000.00"}}, "inputs.amount"),
    ({"inputs": {"amount": "300000"}}, "inputs.amount"),
    ({"inputs": {"amount": 300000.5}}, "inputs.amount"),  # a float is never read
    ({"inputs": {"amount": Decimal("0.005")}}, "inputs.amount"),
    ({"inputs": {"amount": True}}, "inputs.amount"),
    ({"inputs": {"account_restricted": "Yes"}}, "inputs.account_restricted"),
    ({"inputs": {"payee_age_days": -1}}, "inputs.payee_age_days"),
    ({"inputs": {"days_since_contact_change": "None"}}, "inputs.days_since_contact_change"),
    ({"inputs": {"amount": ...}}, "inputs.amount: missing"),
    ({"inputs": {"currency": "USD"}}, "inputs.currency"),
    ({"expected_route": "Hold"}, "expected_route"),
    ({"expected_reason_code": "HLD-OTHER"}, "expected_reason_code"),
    ({"expected_row": 8}, "expected_row"),
    ({"expected_row": True}, "expected_row"),
    ({"procedure_row": "Row 3"}, "procedure_row"),
    ({"procedure_row": ...}, "procedure_row: missing"),
    ({"note": "extra"}, "note"),
])
def test_golden_mapping_refuses_what_it_does_not_recognise(change: dict, where: str) -> None:
    raw = copy.deepcopy(GT01)
    for key, value in change.items():
        if key == "inputs":
            for field, v in value.items():
                raw["inputs"].pop(field) if v is ... else raw["inputs"].__setitem__(field, v)
        elif value is ...:
            raw.pop(key)
        else:
            raw[key] = value
    with pytest.raises(T.GoldenError, match=rf"^GT-01: {re.escape(where)}"):
        T.golden_case(raw)


@pytest.mark.parametrize(("change", "words"), [
    ({"golden": False}, "golden: must be true"),
    ({"procedure": {"id": "DISB-ROUTE-001", "version": "0.2"}}, "procedure:"),
    ({"cases": [GT01, GT01]}, "test IDs repeat"),
    ({"extra": 1}, "expected the keys"),
])
def test_golden_file_is_refused_when_it_is_not_this_procedures(tmp_path: Path, change: dict,
                                                               words: str) -> None:
    path = tmp_path / "disbursement-golden.json"
    path.write_text(json.dumps({**_raw_golden(), **change}, default=str), encoding="utf-8")
    with pytest.raises(T.GoldenError, match=re.escape(words)):
        T.load_suite(path)


def _md_heading(line: str) -> str | None:
    """A Markdown heading's text without pandoc's bold markers; None if the line is not a heading."""
    m = re.match(r"#{1,6}(?:\s+(.*))?$", line.strip())
    return None if m is None else (m.group(1) or "").replace("**", "").strip()


def _md_table(text: str, title: str) -> list[dict[str, str]]:
    """The first table under the heading `title`, as dicts by column. Bold markers are stripped, escaped
    dollars unescaped, and empty headings ignored; the next heading with text ends the section."""
    lines = text.splitlines()
    start = [i for i, ln in enumerate(lines) if _md_heading(ln) == title]
    assert len(start) == 1, f"one '{title}' heading expected in the procedure copy"
    rows = []
    for line in lines[start[0] + 1:]:
        if _md_heading(line):
            break
        if line.strip().startswith("|"):
            cells = line.strip().strip("|").split("|")
            rows.append([c.strip().replace("**", "").replace("\\$", "$") for c in cells])
    header, separator, *body = rows
    assert re.fullmatch(r"[\s:|-]+", "".join(separator)), f"'{title}' is not a Markdown table"
    return [dict(zip(header, row, strict=True)) for row in body]


def test_golden_cases_match_the_procedure_document_cell_for_cell() -> None:
    """The doc (its Markdown copy) and the golden file can't drift apart silently."""
    text = PROCEDURE_MD.read_text(encoding="utf-8")
    cases_table = _md_table(text, "The 11 test cases")
    proves_table = _md_table(text, "What each test proves")
    assert list(cases_table[0]) == ["Test", "Account restriction", "Exploitation concern", "Amount (USD)",
                                    "Payee type", "Payee age (days)", "Days since contact change", "Method",
                                    "Expected route", "Reason code"]
    assert list(proves_table[0]) == ["Test", "Procedure row", "What it proves"]
    yes_no = {"Yes": True, "No": False}
    payee = {"First party": "first_party", "Third party": "third_party"}
    method = {"Wire": "wire", "ACH": "ach", "Check": "check"}
    route = {label: enum for enum, label in E.ROUTE_LABELS.items()}

    def amount(cell: str) -> str | None:
        if cell == "Missing":
            return None
        assert re.fullmatch(r"[0-9]{1,3}(,[0-9]{3})*\.[0-9]{2}", cell), cell
        return cell.replace(",", "")

    def days(cell: str, none_word: str) -> int | None:
        return None if cell == none_word else int(cell)

    golden = _raw_golden()["cases"]
    assert [c["id"] for c in golden] == [r["Test"] for r in cases_table] == [r["Test"] for r in proves_table]
    for case, doc, proves in zip(golden, cases_table, proves_table, strict=True):
        assert case["inputs"] == {
            "account_restricted": yes_no[doc["Account restriction"]],
            "exploitation_concern": yes_no[doc["Exploitation concern"]],
            "amount": amount(doc["Amount (USD)"]),
            "payee_type": payee[doc["Payee type"]],
            "payee_age_days": days(doc["Payee age (days)"], "Missing"),
            "days_since_contact_change": days(doc["Days since contact change"], "None"),
            "method": method[doc["Method"]],
        }, case["id"]
        assert case["expected_route"] == route[doc["Expected route"]], case["id"]
        assert case["expected_reason_code"] == doc["Reason code"], case["id"]
        assert case["procedure_row"] == proves["Procedure row"], case["id"]
        assert case["title"] == proves["What it proves"], case["id"]
    assert T.load_suite(GOLDEN)["cases"]  # and the mapping accepts every case


def test_golden_answers_stay_out_of_the_extraction_side() -> None:
    """CLAUDE.md rule 5 (widened in D68): only evaluation and tests read the golden file."""
    for p in sorted((REPO_ROOT / "scripts").glob("*.py")):
        if p.name != "decision_tests.py":
            assert "disbursement-golden" not in p.read_text(encoding="utf-8"), p.name
    for name in ("prompts.py", "llm_client.py", "build_run.py"):
        assert "decision_tests" not in (REPO_ROOT / "scripts" / name).read_text(encoding="utf-8"), name
    for folder in ("agents", "skills"):
        for p in (REPO_ROOT / folder).rglob("*"):
            if p.suffix in (".md", ".json"):
                assert "disbursement-golden" not in p.read_text(encoding="utf-8"), p


# ---------------------------------------------------------------- output contract

BASE = _load(BOUNDARY)["base"]


def test_decision_fields_and_values() -> None:
    d = E.decide(dict(BASE, amount="50000", payee_type="third_party", payee_age_days=3))
    assert set(d) == {"route", "reason_code", "matched_row", "explanation", "data_problems", "procedure",
                      "model_version", "inputs_used"}
    assert (d["route"], d["reason_code"], d["matched_row"]) == ("SUPERVISOR_APPROVAL", "SUP-NEWPAYEE", 4)
    assert d["procedure"] == {"id": "DISB-ROUTE-001", "version": "0.1"}
    assert re.fullmatch(r"mv-[0-9a-f]{12}", d["model_version"])
    used = d["inputs_used"]
    assert used["amount"] == "50000.00" and used["combined_amount"] == "50000.00"
    assert set(used) == set(E.REQUEST_FIELDS) | {"combined_amount"}
    json.dumps(d)  # plain JSON: money as strings, no Decimal


def test_hld_data_keeps_the_values_as_received() -> None:
    d = E.decide(dict(BASE, amount="5e4"))
    assert d["inputs_used"]["amount"] == "5e4" and d["inputs_used"]["combined_amount"] is None
    assert d["data_problems"] == [{"field": "amount", "problem": d["data_problems"][0]["problem"]}]
    assert "5e4" in d["data_problems"][0]["problem"]


def test_procedure_id_and_version_match_the_procedure_document() -> None:
    text = PROCEDURE_MD.read_text(encoding="utf-8")
    assert re.search(r"\|\s*Procedure ID\s*\|\s*DISB-ROUTE-001\s*\|", text)
    assert re.search(r"\|\s*Version\s*\|\s*0\.1 \(draft\)\s*\|", text)
    assert E.PROCEDURE == {"id": "DISB-ROUTE-001", "version": "0.1"}


@pytest.mark.parametrize(("inputs", "row", "words"), [
    ({"account_restricted": True}, 1, ["restriction"]),
    ({"exploitation_concern": True}, 2, ["exploitation"]),
    ({"amount": "300000.00"}, 3, ["$300,000.00", "$250,000.00 or more"]),
    ({"amount": "60000.00", "payee_type": "third_party", "payee_age_days": 0}, 4,
     ["$60,000.00", "$50,000.00 or more", "third party", "today", "under 30 days"]),
    ({"contact_change_on_record": True, "days_since_contact_change": 1}, 5,
     ["1 day ago", "15 days or fewer"]),
    ({"amount": "12000.00", "payee_type": "third_party", "method": "wire"}, 6,
     ["$12,000.00", "$10,000.00 or more", "by wire"]),
    ({}, 7, ["none of rows 1 to 6 applies"]),
])
def test_explanation_names_the_data_check_the_row_and_the_values(inputs: dict, row: int, words: list) -> None:
    d = E.decide(dict(BASE, **inputs))
    assert d["matched_row"] == row
    text = d["explanation"]
    assert text.startswith("The data check before row 1 passed")
    assert f"row {row}" in text and f"({d['reason_code']})" in text
    for w in words:
        assert w in text
    assert text.count(".") >= 1 and text.endswith(".")


def test_explanation_for_split_and_data_check() -> None:
    split = E.decide(dict(BASE, amount="30000.00", same_day_prior_amount_to_payee="20000.00",
                          payee_type="third_party", payee_age_days=4))
    assert "combined amount $50,000.00 (this request $30,000.00 plus $20,000.00 earlier today" \
        in split["explanation"]
    bad = E.decide({k: v for k, v in BASE.items() if k != "method"})
    assert bad["explanation"].startswith("The data check before row 1 failed (method missing)")
    assert "Hold (HLD-DATA)" in bad["explanation"] and "no row was checked" in bad["explanation"]


def test_largest_and_too_large_amounts() -> None:
    assert E.decide(dict(BASE, amount="999999999999999.99"))["reason_code"] == "SUP-LARGE"
    big = dict(BASE, amount="999999999999999.99", same_day_prior_amount_to_payee="999999999999999.99")
    assert E.decide(big)["inputs_used"]["combined_amount"] == "1999999999999999.98"
    assert E.decide(dict(BASE, amount="1000000000000000.00"))["reason_code"] == "HLD-DATA"
    assert E.decide(dict(BASE, payee_age_days=10**9))["reason_code"] == "HLD-DATA"


def test_request_errors_are_not_decisions() -> None:
    with pytest.raises(E.RequestError, match="must be a JSON object"):
        E.decide(["not", "an", "object"])
    with pytest.raises(E.RequestError) as err:
        E.decide(dict(BASE, disbursement_type="journal", override="SUPERVISOR_APPROVAL"))
    assert [p["field"] for p in err.value.problems] == ["disbursement_type", "override"]
    assert "unknown field" in str(err.value)


# ---------------------------------------------------------------- rule model

MODEL = json.loads(E.MODEL_PATH.read_text(encoding="utf-8"))


def _table(model: dict) -> dict:
    return next(n for n in model["nodes"] if n["id"] == "routing")["content"]


def _params(model: dict) -> list:
    return next(n for n in model["nodes"] if n["id"] == "parameters")["content"]["expressions"]


def _write_model(tmp_path: Path, content: dict) -> Path:
    path = tmp_path / "model.jdm.json"
    path.write_text(json.dumps(content), encoding="utf-8")
    return path


def test_model_file_is_stable_json() -> None:
    from scripts import jsonio
    assert E.MODEL_PATH.read_text(encoding="utf-8") == jsonio.dumps(MODEL)


def test_model_parameters_are_named() -> None:
    assert E.load_model().params == {
        "large_amount": Decimal("250000.00"),
        "new_payee_amount": Decimal("50000.00"),
        "new_payee_age_days": Decimal("30"),
        "contact_change_days": Decimal("15"),
        "third_party_wire_amount": Decimal("10000.00"),
    }
    assert not [p for p in structure_problems(MODEL) if "threshold" in p]


def test_row_5_states_its_guard() -> None:
    """'No contact change on record means row 5 does not apply' is written in row 5 itself. Without it the
    model behaves the same only because ZEN silently fails a null comparison (see the findings below),
    so no behaviour test can notice it missing; this structural check does."""
    assert structure_problems(MODEL) == []
    unguarded = copy.deepcopy(MODEL)
    _table(unguarded)["rules"][4]["contact_on_record"] = ""
    assert any("row 5" in p for p in structure_problems(unguarded))


def test_model_version_ignores_formatting_but_not_content(tmp_path: Path) -> None:
    v = E.load_model().version
    assert E.model_version(json.loads(json.dumps(MODEL, indent=4))) == v
    reordered = dict(reversed(list(MODEL.items())))
    assert E.model_version(reordered) == v
    changed = copy.deepcopy(MODEL)
    _params(changed)[0]["value"] = "250000.01"
    assert E.model_version(changed) != v
    assert E.load_model(_write_model(tmp_path, changed)).version == E.model_version(changed)


@pytest.mark.parametrize("break_it", ["hit_policy", "row_order", "catch_all", "param_expression"])
def test_model_shape_is_checked(tmp_path: Path, break_it: str) -> None:
    bad = copy.deepcopy(MODEL)
    table = _table(bad)
    if break_it == "hit_policy":
        table["hitPolicy"] = "collect"
    elif break_it == "row_order":
        table["rules"][2], table["rules"][3] = table["rules"][3], table["rules"][2]
    elif break_it == "catch_all":
        table["rules"][6]["method"] = '"wire"'
    else:
        _params(bad)[0]["value"] = "2.5e5"
    with pytest.raises(E.ModelError):
        E.load_model(_write_model(tmp_path, bad))


def test_trace_must_agree_with_the_row_column() -> None:
    """At run time the matched rule's position (from ZEN's trace) must equal its row output."""
    bad = copy.deepcopy(MODEL)
    rules = _table(bad)["rules"]
    rules[0]["row"], rules[1]["row"] = "2", "1"  # load_model would refuse this; build the model by hand
    good = E.load_model()
    model = E.RuleModel(good.path, good.version, good.params, good.table_fields,
                        zen.ZenEngine().create_decision(json.dumps(bad)))
    facts, _ = E.data_check(dict(BASE, account_restricted=True))
    with pytest.raises(E.ModelError, match="reported row 2 but matched rule number 1"):
        E.evaluate_table(facts, model)


def test_engine_refuses_to_explain_a_row_with_another_reason_code() -> None:
    """A model whose row 2 returns row 1's reason code would get row 2's explanation: refused (D61)."""
    bad = copy.deepcopy(MODEL)
    _table(bad)["rules"][1]["reason_code"] = '"HLD-RESTRICT"'
    model = E.build_model(bad)
    with pytest.raises(E.ModelError, match="row 2 returned HLD-RESTRICT"):
        E.decide(dict(BASE, exploitation_concern=True), model)


# ---------------------------------------------------------------- ZEN findings (kept as tests)

def test_zen_finding_missing_and_null_look_the_same() -> None:
    """In expressions and table cells, a missing field and a null field are the same value (D56)."""
    assert zen.evaluate_expression("x == null", {}) is True
    assert zen.evaluate_expression("x == null", {"x": None}) is True
    assert zen.evaluate_expression("keys($root)", {"x": None}) == ["x"]  # only introspection tells


def _raw_context(**changes: object) -> dict:
    facts, _ = E.data_check(dict(BASE, amount="300000.00"))
    sent = {f: facts[f] for f in E.load_model().table_fields}
    sent["combined_amount"] = 300000  # an int is exact; only used to reach ZEN directly here
    sent.update(changes)
    return sent


def test_zen_finding_null_in_a_comparison_cell_fails_open() -> None:
    """Called directly, ZEN routes a null amount straight through: rows 3, 4 and 6 just don't match and
    the request falls to row 7. The expression API raises for the same comparison (D56)."""
    raw = E.load_model().decision
    assert raw.evaluate(_raw_context())["result"]["reason_code"] == "SUP-LARGE"
    assert raw.evaluate(_raw_context(combined_amount=None))["result"]["reason_code"] == "STP"
    with pytest.raises(RuntimeError, match="Unsupported type"):
        zen.evaluate_expression("x >= 250000", {"x": None})


@pytest.mark.parametrize(("field", "value"), [
    ("combined_amount", None), ("payee_type", None), ("account_restricted", None), ("method", None),
    ("payee_age_days", None), ("contact_change_on_record", None), ("combined_amount", 300000.0),
])
def test_engine_invariant_never_calls_the_model_with_none_or_float(field: str, value: object) -> None:
    """D61: the engine refuses to evaluate instead of letting the table fail open."""
    facts, _ = E.data_check(dict(BASE, amount="300000.00"))
    facts[field] = value
    with pytest.raises(E.EngineInvariantError, match=field):
        E.evaluate_table(facts)


def test_engine_invariant_allows_only_the_a2_null() -> None:
    facts, _ = E.data_check(dict(BASE))
    assert facts["days_since_contact_change"] is None and facts["contact_change_on_record"] is False
    assert E.evaluate_table(facts)["row"] == 7  # A2: no contact change on record; row 5 guards it
    facts["contact_change_on_record"] = True  # the same null with a change on record is refused
    with pytest.raises(E.EngineInvariantError, match="days_since_contact_change"):
        E.evaluate_table(facts)


def test_zen_finding_numbers() -> None:
    """Decimal inside, float outside, exponents accepted, about 28 significant digits."""
    assert zen.evaluate_expression("0.1 + 0.2 == 0.3") is True
    assert zen.evaluate_expression("a >= 50000", '{"a": 49999.99}') is False
    assert isinstance(zen.evaluate_expression("number('50000.10')"), float)
    assert zen.evaluate_expression("number('1e6') == 1000000") is True
    with pytest.raises(RuntimeError, match="out of range"):
        zen.evaluate_expression("a", '{"a": 99999999999999999999999999999.99}')


# ---------------------------------------------------------------- CLI

CASE = json.dumps(dict(BASE, amount="250000.00"))


def test_cli_prints_the_decision(capsys: pytest.CaptureFixture) -> None:
    assert E.main(["--case", CASE]) == 0
    out = capsys.readouterr().out
    labels = ("Route:", "Reason code:  SUP-LARGE", "Matched row:  3", "Explanation:", "DISB-ROUTE-001 v0.1")
    for label in labels:
        assert label in out


def test_cli_json_and_file(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    f = tmp_path / "case.json"
    f.write_text(CASE, encoding="utf-8")
    assert E.main(["--case-file", str(f), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["reason_code"] == "SUP-LARGE"


def test_cli_request_errors_exit_2(capsys: pytest.CaptureFixture) -> None:
    assert E.main(["--case", json.dumps(dict(BASE, callback_outcome="failed"))]) == 2
    err = capsys.readouterr().err
    assert "Request error: callback_outcome: unknown field" in err
    assert E.main(["--case", "{not json"]) == 2
    assert "not valid JSON" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["NaN", "Infinity", "1e999", "9" * 5000])
def test_cli_refuses_numbers_strict_json_cannot_hold(value: str, capsys: pytest.CaptureFixture) -> None:
    """The CLI reads requests through the same strict parser as the API (D70)."""
    case = json.dumps(dict(BASE, payee_age_days=400)).replace('"payee_age_days": 400',
                                                               f'"payee_age_days": {value}')
    assert E.main(["--case", case]) == 2
    assert "Request error: not valid JSON" in capsys.readouterr().err


NESTED_METHOD = json.dumps(dict(BASE, method="NEST")).replace('"NEST"', "[" * 70 + "]" * 70)


@pytest.mark.parametrize("raw", ["[" * 100_000 + "]" * 100_000, NESTED_METHOD])
def test_cli_refuses_deep_nesting(raw: str, capsys: pytest.CaptureFixture) -> None:
    assert E.main(["--case", raw]) == 2
    assert "nested more than 64 levels" in capsys.readouterr().err


def test_cli_refuses_a_lone_surrogate(capsys: pytest.CaptureFixture) -> None:
    case = json.dumps(dict(BASE, request_id="SYN-X")).replace("SYN-X", "\\ud800")
    assert E.main(["--case", case]) == 2
    assert "surrogate" in capsys.readouterr().err
