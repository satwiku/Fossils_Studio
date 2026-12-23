"""Mutation tests: break copies of the rule model in memory and check that our tests catch every break.

Each mutant is a deep copy of decision/models/disbursement_routing.jdm.json with one change. It is built
with `decision_engine.build_model` (in memory, never written to disk) and run through the same checks
the ordinary tests use (tests/model_checks.py), in this order, stopping at the first that fails:

  1. shape check        build_model's ModelError (hit policy, row numbering, catch-all, parameters)
  2. structural test    what the model must state in its own cells (row 5's guard)
  3. boundary cases     decision/golden/boundary_tests.yaml
  4. reference grid     3,072 boundary requests against tests/reference_routing.py

A mutant that passes all four has survived, and its test fails with the mutant's name.

Mutants: each threshold moved by its smallest step (money ±0.01; days ±1, because day counts are whole
numbers and ±0.01 on a day threshold changes no input's route, so no test could catch it); every
comparison operator swapped (< with <=, >= with >); each pair of neighbouring rows swapped (and
renumbered, so the shape check alone can't catch it); row 5's guard removed; row 7 given a condition.
"""
from __future__ import annotations

import copy
import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from model_checks import boundary_grid, case_failures, compare, parameters, structure_problems, table

from scripts import decision_engine as E

MODEL: dict[str, Any] = json.loads(E.MODEL_PATH.read_text(encoding="utf-8"))
GRID = boundary_grid()
OPERATOR_SWAPS = {"<=": "<", "<": "<=", ">=": ">", ">": ">="}


def killed_by(content: dict[str, Any]) -> str | None:
    """The first check that catches this model, or None if every check passes."""
    try:
        model = E.build_model(content)
    except E.ModelError as exc:
        return f"shape check: {exc}"
    if problems := structure_problems(content):
        return f"structural test: {problems[0]}"
    return behaviour_catch(model)


def behaviour_catch(model: E.RuleModel) -> str | None:
    """Boundary cases, then the reference grid. The engine refusing (ModelError), or any crash, makes our
    tests fail, so it counts as caught."""
    try:
        if failures := case_failures(model):
            return f"boundary case {failures[0]}"
        disagreements, _ = compare(GRID, model, stop_at_first=True)
    except E.ModelError as exc:  # the engine's run-time checks (trace row, reason code per row)
        return f"engine refused: {exc}"
    except Exception as exc:  # noqa: BLE001 - any crash means our tests fail on this model
        return f"crashed: {type(exc).__name__}: {exc}"
    return f"reference grid: {disagreements[0]}" if disagreements else None


def _mutant(change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    content = copy.deepcopy(MODEL)
    change(content)
    return content


def _set_param(index: int, value: str) -> Callable[[dict[str, Any]], None]:
    return lambda m: parameters(m)[index].update(value=value)


def _set_cell(row: int, column: str, value: str) -> Callable[[dict[str, Any]], None]:
    return lambda m: table(m)["rules"][row - 1].update({column: value})


def _swap_rows(upper: int) -> Callable[[dict[str, Any]], None]:
    def change(m: dict[str, Any]) -> None:
        rules = table(m)["rules"]
        i, j = upper - 1, upper
        rules[i], rules[j] = rules[j], rules[i]
        rules[i]["row"], rules[j]["row"] = str(i + 1), str(j + 1)  # renumbered: shape check passes
    return change


def mutants() -> list[tuple[str, dict[str, Any]]]:
    out: list[tuple[str, dict[str, Any]]] = []
    for index, expr in enumerate(parameters(MODEL)):
        name, value = expr["key"].removeprefix("params."), Decimal(expr["value"])
        step = Decimal("1") if name.endswith("_days") else Decimal("0.01")
        for sign, label in ((1, "+"), (-1, "-")):
            mutant = _mutant(_set_param(index, str(value + sign * step)))
            out.append((f"threshold {name} {label}{step}", mutant))
    t = table(MODEL)
    input_ids = [c["id"] for c in t["inputs"]]
    for rule in t["rules"]:
        for column in input_ids:
            cell = rule.get(column, "")
            op = next((o for o in ("<=", ">=", "<", ">") if cell.startswith(o)), None)
            if op:
                swapped = OPERATOR_SWAPS[op] + cell[len(op):]
                out.append((f"row {rule['row']} {column}: '{op}' -> '{OPERATOR_SWAPS[op]}'",
                            _mutant(_set_cell(int(rule["row"]), column, swapped))))
    for upper in range(1, len(t["rules"])):
        out.append((f"rows {upper} and {upper + 1} swapped", _mutant(_swap_rows(upper))))
    out.append(("row 5 guard removed", _mutant(_set_cell(5, "contact_on_record", ""))))
    out.append(("row 7 given a condition", _mutant(_set_cell(7, "method", '"ach"'))))
    return out


MUTANTS = mutants()


@pytest.mark.parametrize(("name", "content"), MUTANTS, ids=[name for name, _ in MUTANTS])
def test_mutant_is_caught(name: str, content: dict[str, Any]) -> None:
    caught = killed_by(content)
    assert caught is not None, (
        f"MUTANT SURVIVED: {name!r}: no shape, structural, boundary or reference check caught it")


def test_behaviour_alone_catches_all_but_the_missing_guard() -> None:
    """Defence in depth: apart from the mutants the shape check rejects, only 'row 5 guard removed' needs
    the structural test. Behaviour can't see it, because ZEN fails a null comparison silently (D56)."""
    needs_structure = []
    for name, content in MUTANTS:
        try:
            model = E.build_model(content)
        except E.ModelError:
            continue
        if behaviour_catch(model) is None:
            needs_structure.append(name)
    assert needs_structure == ["row 5 guard removed"]


def test_the_real_model_is_not_flagged() -> None:
    """Otherwise every mutant would look caught."""
    assert killed_by(copy.deepcopy(MODEL)) is None


def test_the_mutant_list_is_complete() -> None:
    names = [n for n, _ in MUTANTS]
    assert len(names) == len(set(names)) == 23
    assert sum(n.startswith("threshold ") for n in names) == 10  # 5 parameters x 2
    assert sum("->" in n for n in names) == 5  # rows 3, 4 (amount, age), 5, 6
    assert sum("swapped" in n for n in names) == 6
    assert all(content != MODEL for _, content in MUTANTS)
    assert MODEL == json.loads(E.MODEL_PATH.read_text(encoding="utf-8"))  # the real model is untouched
