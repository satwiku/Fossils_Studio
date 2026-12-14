"""Define entries are evaluated in dependency order (DECISIONS D47)."""
from __future__ import annotations

import pytest

from scripts.notation import Evaluator, NotationError, define_order, validate_logic


def calc(define):
    return {"kind": "calculation", "define": define, "result": {"y": "c"}}


def test_define_order_is_by_dependency_not_by_writing():
    a = {"c": "b * 10", "a": "x + 1", "b": "a + 1"}
    assert define_order(a) == ["a", "b", "c"]
    for define in (a, dict(sorted(a.items())), dict(reversed(list(a.items())))):
        assert Evaluator({"k": {"logic": calc(define)}}).run("k", {"x": 1}) == {"y": 30}


def test_define_cycle_fails_validate_logic():
    problems = validate_logic(calc({"a": "c + 1", "b": "a + 1", "c": "b + 1"}))
    assert problems == ["define entries form a cycle: a -> c -> b -> a (entries involved: ['a', 'b', 'c'])"]
    with pytest.raises(NotationError, match="cycle"):
        Evaluator({"k": {"logic": calc({"a": "c", "c": "a"})}}).run("k", {})


def test_define_that_reads_itself_is_a_cycle():
    assert validate_logic(calc({"c": "c + 1"})) == [
        "define entries form a cycle: c -> c (entries involved: ['c'])"]


def test_define_reading_undefined_name_fails_validate_logic():
    logic = calc({"c": "x + ghost"})
    assert validate_logic(logic) == []  # outside names unknown: only cycles can be checked
    assert validate_logic(logic, known={"x"}) == [
        "define 'c' reads ['ghost'], which is never defined (not an input, parameter, "
        "dependency output or define)"]
    assert validate_logic(logic, known={"x", "ghost"}) == []


def test_common_cases_full_grid_and_seeded_sample(monkeypatch):
    from scripts import behaviour
    meta = {"INPUTS": {"a": {}, "b": {}}, "DOMAIN": {"a": [1, 2, 3], "b": ["x", "y"]}}
    assert behaviour.grid_info(meta) == {"grid": "full", "grid_size": 6, "cases": 6}
    assert behaviour.common_cases(meta)[:3] == [{"a": 1, "b": "x"}, {"a": 1, "b": "y"}, {"a": 2, "b": "x"}]
    monkeypatch.setattr(behaviour, "MAX_COMMON_CASES", 4)
    assert behaviour.grid_info(meta) == {"grid": "sample", "grid_size": 6, "cases": 4, "seed": 0}
    sample = behaviour.common_cases(meta)
    assert sample == behaviour.common_cases(meta) and len(sample) == 4
    full = [{"a": a, "b": b} for a in (1, 2, 3) for b in ("x", "y")]
    assert all(c in full for c in sample)
    with pytest.raises(ValueError, match="no values"):
        behaviour.grid_info({"INPUTS": {"a": {}, "c": {}}, "DOMAIN": {"a": [1]}})


def test_agreement_only_where_both_apply_and_on_shared_outputs():
    from scripts.behaviour import agreement
    ta = {(0,): {"y": 1, "z": 5}, (1,): {"y": 2, "z": 5}, (2,): {"y": 3, "z": 5}}
    tb = {(1,): {"y": 2}, (2,): {"y": 4}, (3,): {"y": 9}}
    assert agreement(ta, tb) == {"agreement": 0.5, "cases": 2, "cells": 2, "outputs": ["y"]}
    assert agreement(ta, {(7,): {"y": 1}})["agreement"] is None
