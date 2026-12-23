"""The GoRules model against a second opinion written straight from the procedure
(tests/reference_routing.py).

Two input sets, both through the full engine (`decide`): a grid over every named boundary, and 5,000
seeded random requests (`random.Random(0)`) weighted towards the boundaries. They must agree on every
input. Reported numbers say what was tested.
"""
from __future__ import annotations

import random
from decimal import Decimal

from model_checks import AMOUNT_EDGES, METHODS, PAYEES, boundary_grid, compare, request


def test_boundary_grid_agrees() -> None:
    reqs = boundary_grid()
    disagreements, rows = compare(reqs)
    assert disagreements == []
    assert len(reqs) == 3072 and set(rows) == set(range(1, 8)), rows


def _amount(rng: random.Random) -> str:
    if rng.random() < 0.5:
        edge = Decimal(rng.choice(AMOUNT_EDGES[1:]))
        return str(max(Decimal("0.01"), edge + Decimal(rng.choice([-1, 0, 1])) * Decimal("0.01")))
    return f"{Decimal(rng.randint(1, 40_000_000)) / 100:.2f}"


def _days(rng: random.Random) -> int:
    return rng.choice([0, 1, 14, 15, 16, 29, 30, 31]) if rng.random() < 0.6 else rng.randint(0, 3650)


def test_seeded_random_requests_agree() -> None:
    rng = random.Random(0)
    reqs = []
    for n in range(5000):
        total = _amount(rng)
        prior = "0.00"
        if rng.random() < 0.25:  # a split request: part of the total went earlier today
            cents = int(Decimal(total) * 100)
            prior_cents = rng.randint(0, cents - 1)
            total, prior = f"{Decimal(cents - prior_cents) / 100:.2f}", f"{Decimal(prior_cents) / 100:.2f}"
        reqs.append(request(
            total, prior, rng.choice(PAYEES), _days(rng),
            None if rng.random() < 0.4 else _days(rng), rng.choice(METHODS),
            rng.random() < 0.05, rng.random() < 0.05, n))
    disagreements, rows = compare(reqs)
    assert disagreements == []
    assert sum(rows.values()) == 5000 and set(rows) == set(range(1, 8)), rows
