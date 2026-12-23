"""One test per assumption A1-A7 (scripts/disbursement_assumptions.py), plus a check that none is missed.

When the Business SME answers an open question, change the assumption in one place and flip its test here.
"""
from __future__ import annotations

import importlib
import re
import sys

import pytest
import yaml

from scripts import decision_engine as E
from scripts import decision_tests as T
from scripts import disbursement_assumptions as A
from scripts.settings import REPO_ROOT

BASE = yaml.safe_load((REPO_ROOT / "decision" / "golden" / "boundary_tests.yaml").read_text())["base"]
PLAN = REPO_ROOT / "docs" / "disbursement" / "PLAN.md"


def decide(**changes) -> dict:
    request = dict(BASE)
    for key, value in changes.items():
        if value is ...:
            request.pop(key)
        else:
            request[key] = value
    return E.decide(request)


def route(d: dict) -> tuple:
    return d["route"], d["reason_code"], d["matched_row"]


HLD_DATA = ("HOLD", "HLD-DATA", "data_check")


def test_A1_data_check_runs_before_row_1() -> None:
    d = decide(account_restricted=True, amount=...)
    assert route(d) == HLD_DATA  # not HLD-RESTRICT
    assert d["data_problems"] == [{"field": "amount", "problem": "missing"}]
    assert route(decide(account_restricted=True)) == ("HOLD", "HLD-RESTRICT", 1)


def test_A2_no_contact_change_is_false_with_null_days() -> None:
    # none on record: row 5 does not apply
    assert route(decide(contact_change_on_record=False, days_since_contact_change=None))[2] == 7
    # missing is not none
    assert route(decide(contact_change_on_record=...)) == HLD_DATA
    assert route(decide(days_since_contact_change=...)) == HLD_DATA
    # the pair must agree
    assert route(decide(contact_change_on_record=True, days_since_contact_change=None)) == HLD_DATA
    assert route(decide(contact_change_on_record=False, days_since_contact_change=3)) == HLD_DATA
    assert route(decide(contact_change_on_record=True, days_since_contact_change=3))[2] == 5
    # the golden tests (D68) carry only the days: null there is none on record, null elsewhere is missing
    golden = {"account_restricted": False, "exploitation_concern": False, "amount": "500.00",
              "payee_type": "first_party", "payee_age_days": 365, "method": "ach"}
    none = T.golden_request("GT-A2", {**golden, "days_since_contact_change": None})
    assert (none["contact_change_on_record"], none["days_since_contact_change"]) == (False, None)
    assert route(E.decide(none))[2] == 7
    assert route(E.decide(T.golden_request("GT-A2", {**golden, "days_since_contact_change": 15})))[2] == 5
    missing = E.decide(T.golden_request("GT-A2", {**golden, "amount": None,
                                                   "days_since_contact_change": None}))
    assert route(missing) == HLD_DATA and [p["field"] for p in missing["data_problems"]] == ["amount"]


def test_A3_split_requests_use_the_combined_amount_and_the_current_method() -> None:
    d = decide(amount="30000.00", same_day_prior_amount_to_payee="20000.00", payee_type="third_party",
               payee_age_days=10)
    assert route(d) == ("SUPERVISOR_APPROVAL", "SUP-NEWPAYEE", 4)
    assert d["inputs_used"]["combined_amount"] == "50000.00"
    assert route(decide(amount="200000.00", same_day_prior_amount_to_payee="50000.00"))[2] == 3
    # $6k wire after $6k earlier today: row 6 by the current method; $6k ACH: not row 6
    six = {"amount": "6000.00", "same_day_prior_amount_to_payee": "6000.00", "payee_type": "third_party"}
    assert route(decide(**six, method="wire"))[2] == 6
    assert route(decide(**six, method="ach"))[2] == 7
    # required: "0.00" means none, leaving it out is HLD-DATA
    assert route(decide(same_day_prior_amount_to_payee="0.00"))[2] == 7
    assert route(decide(same_day_prior_amount_to_payee=...)) == HLD_DATA
    from decimal import Decimal
    assert A.combined_amount(Decimal("0.10"), Decimal("0.20")) == Decimal("0.30")


def test_A4_days_are_whole_numbers_not_dates() -> None:
    for field in ("payee_age_days",):
        assert route(decide(**{field: "2026-12-01"})) == HLD_DATA
        assert route(decide(**{field: 3.0})) == HLD_DATA
        assert route(decide(**{field: "3"})) == HLD_DATA
    assert route(decide(contact_change_on_record=True, days_since_contact_change="2026-12-10")) == HLD_DATA
    assert A.days_problem(0) is None and A.days_problem(True) is not None


@pytest.mark.parametrize(("field", "value"), [
    ("amount", "0.00"), ("amount", "0"), ("amount", "-5.00"), ("amount", "-0"),
    ("amount", "5000.001"), ("amount", "1e4"), ("amount", "5,000.00"), ("amount", "+5000"),
    ("amount", " 5000"), ("amount", "5000."), ("amount", ".50"), ("amount", "abc"), ("amount", ""),
    ("amount", "٥٠٠٠"), ("amount", 5000), ("amount", 5000.0), ("amount", True),
    ("amount", "1000000000000000"),
    ("same_day_prior_amount_to_payee", "-0.01"), ("same_day_prior_amount_to_payee", 0),
    ("same_day_prior_amount_to_payee", "-0"), ("same_day_prior_amount_to_payee", "-0.00"),  # D70
    ("payee_type", "trust"), ("payee_type", "Third_Party"), ("payee_type", ""),
    ("method", "Wire"), ("method", "journal"), ("method", None),
    ("payee_age_days", -1), ("payee_age_days", True),
    ("account_restricted", "no"), ("exploitation_concern", 0),
])
def test_A5_unreadable_values_give_hld_data(field: str, value: object) -> None:
    d = decide(**{field: value})
    assert route(d) == HLD_DATA
    assert [p["field"] for p in d["data_problems"]] == [field]


def test_A5_readable_amounts_are_normalised() -> None:
    for raw, normal in [("50000", "50000.00"), ("50000.5", "50000.50"), ("0050000.00", "50000.00"),
                        ("0.01", "0.01"), ("999999999999999.99", "999999999999999.99")]:
        assert decide(amount=raw)["inputs_used"]["amount"] == normal
    used = decide(same_day_prior_amount_to_payee="0")["inputs_used"]
    assert used["same_day_prior_amount_to_payee"] == "0.00"


@pytest.mark.parametrize("field", ["disbursement_type", "transfer_kind", "is_fee_debit"])
def test_A6_out_of_scope_is_not_modelled(field: str) -> None:
    with pytest.raises(E.RequestError) as err:
        decide(**{field: "journal"})
    assert err.value.problems == [{"field": field, "problem": "unknown field (not in the request contract)"}]


@pytest.mark.parametrize("field", ["callback_outcome", "override", "override_route", "status"])
def test_A7_callback_outcomes_and_overrides_are_not_modelled(field: str) -> None:
    with pytest.raises(E.RequestError) as err:
        decide(**{field: "failed"})
    assert [p["field"] for p in err.value.problems] == [field]


# ---------------------------------------------------------------- every assumption has a test

def test_every_assumption_has_its_own_test_and_matches_plan() -> None:
    ids = [a.id for a in A.ASSUMPTIONS]
    assert ids == [f"A{n}" for n in range(1, 8)]
    module = sys.modules[__name__]
    for aid in ids:
        assert any(name.startswith(f"test_{aid}_") for name in dir(module)), f"{aid} has no test_{aid}_..."
    plan_ids = re.findall(r"^\| (A\d+) \|", PLAN.read_text(encoding="utf-8"), flags=re.M)
    assert plan_ids == ids, "PLAN.md's assumption table and scripts/disbursement_assumptions.py differ"
    for a in A.ASSUMPTIONS:
        module_name, attr = a.where.split(":")
        assert hasattr(importlib.import_module(module_name), attr), a.where
        assert a.statement and a.open_question
