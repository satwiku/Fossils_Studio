"""The checks that guard the rule model, as functions of a model, so the ordinary tests and the mutation
tests (tests/test_model_mutations.py) run exactly the same code.

- `structure_problems(content)`: what the model must say in its own cells (row 5's guard, no thresholds
  typed into cells). Needed because behaviour tests can't see a missing guard (D56).
- `case_failures(model)`: our boundary cases (decision/golden/boundary_tests.yaml).
- `boundary_grid()` + `compare(requests, model)`: the model against tests/reference_routing.py.
"""
from __future__ import annotations

import itertools
import re
from collections import Counter
from decimal import Decimal
from typing import Any

import reference_routing as R

from scripts import decision_engine as E
from scripts import decision_tests as T

AMOUNT_EDGES = ["0.01", "9999.99", "10000.00", "49999.99", "50000.00", "249999.99", "250000.00", "300000.00"]
AGE_EDGES = [0, 29, 30, 365]
CONTACT_EDGES = [None, 0, 15, 16]
METHODS = ["wire", "ach", "check"]
PAYEES = ["first_party", "third_party"]
FLAGS = [(False, False), (True, False), (False, True), (True, True)]


def table(content: dict[str, Any]) -> dict[str, Any]:
    return next(n for n in content["nodes"] if n["id"] == "routing")["content"]


def parameters(content: dict[str, Any]) -> list[dict[str, Any]]:
    return next(n for n in content["nodes"] if n["id"] == "parameters")["content"]["expressions"]


def structure_problems(content: dict[str, Any]) -> list[str]:
    t = table(content)
    problems = []
    row5 = t["rules"][4] if len(t["rules"]) > 4 else {}
    if row5.get("row") != "5" or row5.get("contact_on_record") != "true" \
            or row5.get("contact_days") != "<= params.contact_change_days":
        problems.append("row 5 must state 'contact change on record' = true and days <= contact_change_days")
    input_ids = {c["id"] for c in t["inputs"]}
    cells = " ".join(v for r in t["rules"] for k, v in r.items() if k in input_ids)
    if re.search(r"\d{2,}", cells):
        problems.append("a threshold is typed into a table cell instead of the Parameters node")
    return problems


def case_failures(model: E.RuleModel | None = None) -> list[str]:
    suite = T.run_suite(T.BOUNDARY_FILE, model)
    return [f"{c['id']} ({c['title']}): expected {c['expected']}, got {c['actual']}"
            for c in suite["cases"] if not c["passed"]]


def request(amount: str, prior: str, payee: str, age: int, contact: int | None, method: str,
            restricted: bool, concern: bool, n: int) -> dict[str, Any]:
    return {
        "request_id": f"SYN-REF-{n:05d}",
        "business_date": "2026-12-18",
        "amount": amount,
        "same_day_prior_amount_to_payee": prior,
        "payee_type": payee,
        "payee_age_days": age,
        "contact_change_on_record": contact is not None,
        "days_since_contact_change": contact,
        "account_restricted": restricted,
        "exploitation_concern": concern,
        "method": method,
    }


def boundary_grid() -> list[dict[str, Any]]:
    """Every named boundary crossed with every payee type, method and flag combination: 3,072 requests."""
    grid = itertools.product(AMOUNT_EDGES, PAYEES, AGE_EDGES, CONTACT_EDGES, METHODS, FLAGS)
    return [request(a, "0.00", p, age, c, m, r, x, n) for n, (a, p, age, c, m, (r, x)) in enumerate(grid)]


def compare(requests: list[dict[str, Any]], model: E.RuleModel | None = None,
            stop_at_first: bool = False) -> tuple[list[str], Counter]:
    """(disagreements, matched rows) between the engine and the reference."""
    disagreements: list[str] = []
    rows: Counter = Counter()
    for req in requests:
        d = E.decide(req, model)
        used = d["inputs_used"]
        want = R.route(dict(used, combined_amount=Decimal(used["combined_amount"])))
        got = (d["matched_row"], d["route"], d["reason_code"])
        rows[d["matched_row"]] += 1
        if got != want:
            disagreements.append(f"model {got} != reference {want} for {req}")
            if stop_at_first:
                break
    return disagreements, rows
