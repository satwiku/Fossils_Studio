"""A second opinion on the routing table, written straight from DISB-ROUTE-001 v0.1. Tests only.

It deliberately repeats the procedure's thresholds instead of reading the rule model, and imports
nothing from the engine, so that a slip in either one shows up as a disagreement. It covers the
7-row table only: its input is a request that has already passed the data check, with
`combined_amount` (amount + same-day prior amount to the payee, A3) as the amount.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

# "Routing decision table", DISB-ROUTE-001 v0.1.
LARGE = Decimal("250000.00")  # row 3: 250,000.00 or more
NEW_PAYEE_AMOUNT = Decimal("50000.00")  # row 4: 50,000.00 or more
NEW_PAYEE_AGE_UNDER = 30  # row 4: payee age under 30 days
CONTACT_CHANGE_AT_MOST = 15  # row 5: 15 days or fewer
THIRD_PARTY_WIRE_AMOUNT = Decimal("10000.00")  # row 6: 10,000.00 or more


def route(f: dict[str, Any]) -> tuple[int, str, str]:
    """(row, route, reason code) for checked facts. Rows are checked top to bottom; first match wins."""
    amount: Decimal = f["combined_amount"]
    third_party = f["payee_type"] == "third_party"
    if f["account_restricted"]:
        return 1, "HOLD", "HLD-RESTRICT"
    if f["exploitation_concern"]:
        return 2, "HOLD", "HLD-EXPLOIT"
    if amount >= LARGE:
        return 3, "SUPERVISOR_APPROVAL", "SUP-LARGE"
    if amount >= NEW_PAYEE_AMOUNT and third_party and f["payee_age_days"] < NEW_PAYEE_AGE_UNDER:
        return 4, "SUPERVISOR_APPROVAL", "SUP-NEWPAYEE"
    # "No contact change on record means row 5 does not apply."
    if f["contact_change_on_record"] and f["days_since_contact_change"] <= CONTACT_CHANGE_AT_MOST:
        return 5, "CALLBACK", "CBK-CONTACT"
    if amount >= THIRD_PARTY_WIRE_AMOUNT and third_party and f["method"] == "wire":
        return 6, "CALLBACK", "CBK-3P-WIRE"
    return 7, "STRAIGHT_THROUGH", "STP"
