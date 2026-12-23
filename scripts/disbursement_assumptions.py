"""Assumptions A1-A7 for disbursement routing (DISB-ROUTE-001 v0.1), in one place.

Each assumption is something the procedure leaves open until the Business SME answers. It is recorded here
once, with its current choice and the open question, and the code that depends on it uses the
constants and helpers below (or names its `where`). Each one has its own test in
`tests/test_disbursement_assumptions.py`, named `test_A<n>_...`; a check there fails if an
assumption has no test or if these IDs differ from the table in `docs/disbursement/PLAN.md`.

Changing an assumption = change its constant or helper here, its row in PLAN.md, and its test.
"""
from __future__ import annotations

import argparse
import re
from dataclasses import asdict, dataclass
from decimal import Decimal

from scripts import jsonio


@dataclass(frozen=True)
class Assumption:
    id: str
    statement: str
    open_question: str
    where: str  # the code that carries it: "module:name"


ASSUMPTIONS: tuple[Assumption, ...] = (
    Assumption(
        "A1",
        "The data check runs before row 1: any missing or unreadable fact gives HOLD / HLD-DATA, "
        "even on a restricted account.",
        "HLD-DATA or HLD-RESTRICT when both apply?",
        "scripts.decision_engine:decide",
    ),
    Assumption(
        "A2",
        "'No contact change on record' is contact_change_on_record: false, with "
        "days_since_contact_change: null. A missing field is HLD-DATA; true with null days, or false "
        "with a number of days, is HLD-DATA. The golden tests carry only days_since_contact_change: "
        "null there is read as no change on record, and null in any other input as missing (HLD-DATA) "
        "(D68, to be confirmed).",
        "How will real data show 'none' versus 'missing'? In the golden tests, does a null "
        "days_since_contact_change mean no change on record?",
        "scripts.disbursement_assumptions:contact_change_problems",
    ),
    Assumption(
        "A3",
        "Split requests: the combined amount = amount + same_day_prior_amount_to_payee (required; "
        "'0.00' means none), supplied by the caller. The combined amount is used for every amount "
        "threshold; the method is the current request's method. The API keeps no history.",
        "Does the caller send the total, or does the API add up the day's requests? "
        "Does a $6k ACH plus a $6k wire to the same third party meet row 6?",
        "scripts.disbursement_assumptions:combined_amount",
    ),
    Assumption(
        "A4",
        "Day inputs are whole numbers of calendar days, not dates.",
        "Days, or dates we convert?",
        "scripts.disbursement_assumptions:days_problem",
    ),
    Assumption(
        "A5",
        "Unreadable means: an amount that is not a plain number with at most 2 decimals, has a minus "
        "sign, or is <= 0 (a prior amount may be 0.00); a payee type or method outside the fixed "
        "lists (exact, lowercase); days that are negative or not whole numbers. Engine limits, not "
        "policy: at most 15 digits before the decimal point and at most 9 digits of days.",
        "Is that the right list? Is an unknown payee type third party (the procedure's wording) "
        "rather than HLD-DATA?",
        "scripts.disbursement_assumptions:amount_problem",
    ),
    Assumption(
        "A6",
        "Out-of-scope requests (journals, securities transfers, fee debits) are not modelled. The "
        "request has no scope field; a request that carries one is rejected as a request error.",
        "Reject them, or route them anyway?",
        "scripts.decision_engine:REQUEST_FIELDS",
    ),
    Assumption(
        "A7",
        "Callback outcomes and overrides are out of scope until DF6. The request has no workflow "
        "fields; a request that carries one is rejected as a request error.",
        "Are they part of the demo?",
        "scripts.decision_engine:REQUEST_FIELDS",
    ),
)

# A5: amounts. A plain number: optional leading minus (read, then refused: D58, D70), ASCII digits,
# optional point and 1-2 digits.
# No exponent, comma, plus sign, spaces, or a bare/trailing point.
AMOUNT_PATTERN = re.compile(r"-?[0-9]+(?:\.[0-9]{1,2})?")
MAX_AMOUNT_INTEGER_DIGITS = 15  # engine limit: ZEN numbers hold about 28 significant digits
CENT = Decimal("0.01")

# A5: closed lists, exact lowercase values.
PAYEE_TYPES: tuple[str, ...] = ("first_party", "third_party")
METHODS: tuple[str, ...] = ("wire", "ach", "check")

# A4/A5: days are whole numbers of calendar days, 0 or more.
MAX_DAYS = 999_999_999  # engine limit, not policy


def amount_problem(value: object, *, allow_zero: bool = False) -> tuple[Decimal | None, str | None]:
    """A5: parse a money string. Returns (amount normalised to 2 places, None) or (None, problem)."""
    if not isinstance(value, str):
        return None, f"must be a string such as \"50000.00\" (got {type(value).__name__})"
    if not AMOUNT_PATTERN.fullmatch(value):
        return None, (f"{value!r} is not a plain number with at most 2 decimals "
                      "(no exponent, comma, plus sign or spaces)")
    amount = Decimal(value).quantize(CENT)
    if len(value.lstrip("-").split(".")[0].lstrip("0")) > MAX_AMOUNT_INTEGER_DIGITS:
        return None, f"{value!r} has more than {MAX_AMOUNT_INTEGER_DIGITS} digits before the decimal point"
    # A minus sign always counts as below zero, so "-0.00" is refused too, not read as zero (D70).
    if value.startswith("-") or (amount == 0 and not allow_zero):
        return None, f"{value!r} must be {'0.00 or more' if allow_zero else 'more than 0.00'}"
    return amount, None


def days_problem(value: object) -> str | None:
    """A4/A5: a day count must be a whole number (JSON integer, not a date, string or bool), 0 or more."""
    if isinstance(value, bool) or not isinstance(value, int):
        return f"must be a whole number of days (got {type(value).__name__} {value!r})"
    if value < 0:
        return f"{value} is negative"
    if value > MAX_DAYS:
        return f"{value} is more than {MAX_DAYS}"
    return None


def contact_change_problems(on_record: object, days: object) -> dict[str, str]:
    """A2: the two contact-change fields together. Both keys must be present (checked by the caller).

    on_record true needs days as a day count; on_record false needs days null.
    """
    problems: dict[str, str] = {}
    if not isinstance(on_record, bool):
        problems["contact_change_on_record"] = f"must be true or false (got {on_record!r})"
        if days is not None and (p := days_problem(days)):
            problems["days_since_contact_change"] = p
        return problems
    if on_record:
        if days is None:
            problems["days_since_contact_change"] = "is null, but contact_change_on_record is true"
        elif p := days_problem(days):
            problems["days_since_contact_change"] = p
    elif days is not None:
        problems["days_since_contact_change"] = (
            f"is {days!r}, but contact_change_on_record is false (use null for no change on record)")
    return problems


def combined_amount(amount: Decimal, prior_same_day_to_payee: Decimal) -> Decimal:
    """A3: the amount every threshold is checked against."""
    return (amount + prior_same_day_to_payee).quantize(CENT)


def as_dicts() -> list[dict[str, str]]:
    return [asdict(a) for a in ASSUMPTIONS]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="List the disbursement routing assumptions A1-A7 as JSON.")
    ap.parse_args(argv)
    print(jsonio.dumps(as_dicts()), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
