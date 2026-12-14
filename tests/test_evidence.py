"""Evidence check (E1–E7), shown on the Gilded Rose answer key.

The 8 answer-key rules are turned into draft cards INSIDE this test (tests may read
answer-keys/; nothing here reaches an agent). They must pass every gate against the real code.
Then single planted faults must each be caught by the right gate.

    pytest -v tests/test_evidence.py
"""
import copy
import itertools
import json
import textwrap
from pathlib import Path

import pytest
import yaml

from scripts import harness
from scripts.check_evidence import (
    UNOBSERVABLE,
    EvidenceContext,
    check_card,
    check_dispositions,
    check_extraction,
    failed_gates,
    same_value,
)
from scripts.extract_code_facts import facts_for_file
from scripts.notation import Evaluator, names_used
from scripts.snapshot_repo import repo_config, snapshot_dir

ROOT = Path(__file__).resolve().parents[1]
GR_ROOT = snapshot_dir("GR", repo_config("GR")["commit"])
GR_PATH = "python/gilded_rose.py"
ADAPTER = ROOT / "adapters" / "gilded_rose.py"
needs_gr = pytest.mark.skipif(not GR_ROOT.is_dir(),
                              reason="no GR snapshot: run scripts.snapshot_repo --repo GR")


# ── building draft cards from the answer key (test-only) ───────────────────────────────


def _exprs(logic):
    out = [logic[k] for k in ("applies_when", "holds") if k in logic]
    out += list((logic.get("define") or {}).values()) + list((logic.get("result") or {}).values())
    for r in logic.get("rules", []):
        out += ([r["when"]] if "when" in r else []) + list(r["then"].values())
    return out


def build_gr_cards(facts, meta):
    """The answer key's rules as minimal draft cards, in key order (d1 … d8)."""
    key = yaml.safe_load((ROOT / "answer-keys" / "gilded-rose.yaml").read_text())
    refs = {r["key"]: f"d{i}" for i, r in enumerate(key["rules"], 1)}
    cand_by_line = {c["line"]: c["id"] for c in facts["candidates"]}
    cards = []
    for r in key["rules"]:
        used = set().union(*(names_used(e) for e in _exprs(r["logic"])))
        cards.append({
            "schema_version": "1.0", "draft_ref": refs[r["key"]], "status": "draft",
            "name": r["name"], "type": r["type"],
            "statement": f"Answer-key rule {r['key']}: {r['name']}.",
            "inputs": [{"name": n, "term": v["term"], "type": v["type"]}
                       for n, v in meta["INPUTS"].items() if n in used],
            "outputs": [{"name": o, "term": o.replace("_", " "),
                         "type": meta["OUTPUTS"].get(o, {}).get("type", "str")} for o in r["outputs"]],
            "logic": r["logic"],
            "depends_on": [refs[d] for d in r.get("depends_on", [])],
            "source": {"path": r["path"], "symbol": r["symbol"],
                       "lines": {"start": min(r["anchor_lines"]), "end": max(r["anchor_lines"])}},
            "covers_candidates": [cand_by_line[n] for n in r["anchor_lines"] if n in cand_by_line],
            "test_vectors": [],
        })
    # three vectors per card, from DOMAIN, inside the card's applies_when
    registry = {c["draft_ref"]: c for c in cards}
    ev = Evaluator(registry)
    names = list(meta["DOMAIN"])
    domain = [dict(zip(names, combo, strict=True)) for combo in itertools.product(*meta["DOMAIN"].values())]
    for c in cards:
        if c["logic"]["kind"] == "invariant":
            picks = domain[:3]
        else:
            picks = [case for case in domain if ev.run(c["draft_ref"], case) is not None][:3]
        c["test_vectors"] = [{"inputs": case, "purpose": "example"} for case in picks]
    return cards


def gr_dispositions(cards, facts):
    """Each candidate → the first card covering it (every GR candidate is covered)."""
    out = []
    for cand in facts["candidates"]:
        ref = next(c["draft_ref"] for c in cards if cand["id"] in c["covers_candidates"])
        out.append({"candidate_id": cand["id"], "decision": "rule", "card_ref": ref})
    return out


@pytest.fixture(scope="module")
def gr():
    if not GR_ROOT.is_dir():
        pytest.skip("no GR snapshot")
    facts = facts_for_file(GR_ROOT, GR_PATH)
    meta = harness.load_adapter_meta(ADAPTER)
    cards = build_gr_cards(facts, meta)
    ctx = EvidenceContext(facts=facts, snapshot_root=GR_ROOT, adapter_path=ADAPTER, meta=meta,
                          registry={c["draft_ref"]: c for c in cards})
    result = check_extraction(cards, gr_dispositions(cards, facts), facts, ctx)
    return {"facts": facts, "meta": meta, "cards": cards, "ctx": ctx, "result": result}


def _card(gr, name):
    return copy.deepcopy(next(c for c in gr["cards"] if c["name"] == name))


def _check(gr, card, extra_registry=None):
    reg = {**gr["ctx"].registry, card["draft_ref"]: card, **(extra_registry or {})}
    ctx = EvidenceContext(facts=gr["facts"], snapshot_root=GR_ROOT, adapter_path=ADAPTER, meta=gr["meta"],
                          registry=reg)
    return check_card(card, ctx)


def gr_table() -> str:
    """Cases checked / passed per answer-key card (for the M3 report)."""
    facts = facts_for_file(GR_ROOT, GR_PATH)
    meta = harness.load_adapter_meta(ADAPTER)
    cards = build_gr_cards(facts, meta)
    ctx = EvidenceContext(facts=facts, snapshot_root=GR_ROOT, adapter_path=ADAPTER, meta=meta,
                          registry={c["draft_ref"]: c for c in cards})
    res = check_extraction(cards, gr_dispositions(cards, facts), facts, ctx)
    rows = ["| Card | Name | Kind | Cases applicable | Cases checked | Cases passed | E1–E7 |",
            "|---|---|---|---|---|---|---|"]
    for c in cards:
        r = res["cards"][c["draft_ref"]]
        note = " (unobservable)" if UNOBSERVABLE in r["gates"]["E7"]["messages"] else ""
        rows.append(f"| {c['draft_ref']} | {c['name']} | {c['logic']['kind']} | {r['cases_applicable']} | "
                    f"{r['cases_checked']}{note} | {r['cases_checked'] - r['mismatch_count']} | "
                    f"{'all pass' if r['passed'] else ', '.join(failed_gates(r))} |")
    disp = res["dispositions"]
    rows.append(f"\ndispositions: {'ok' if disp['passed'] else disp['messages']}")
    return "\n".join(rows)


# ── the answer key passes every gate ───────────────────────────────────────────────────


@needs_gr
def test_answer_key_cards_pass_every_gate(gr):
    res = gr["result"]
    assert len(gr["cards"]) == 8
    for ref, r in res["cards"].items():
        assert r["passed"], (ref, {g: v for g, v in r["gates"].items() if v["passed"] is not True})
        assert all(r["gates"][g]["passed"] is True for g in r["gates"])
        assert r["mismatches"] == [] and r["cases_applicable"] > 0
    assert res["dispositions"]["passed"], res["dispositions"]["messages"]
    assert res["passed"]


@needs_gr
def test_classification_card_is_verified_through_dependents(gr):
    r = gr["result"]["cards"]["d1"]  # item category: no adapter output
    assert r["cases_checked"] == 0
    assert UNOBSERVABLE in r["gates"]["E7"]["messages"]
    assert all(v["passed"] is None and v["notation_result"] for v in r["test_vectors"])


@needs_gr
def test_cases_include_span_constants_and_neighbours(gr):
    card = _card(gr, "Backstage pass quality by days to concert")  # span 15–33: constants 0, 1, 6, 11, 50
    cases = harness.build_cases(card, gr["meta"], gr["facts"], card["test_vectors"])
    assert cases[:3] == [v["inputs"] for v in card["test_vectors"]]
    sell_in = {c["sell_in"] for c in cases}
    assert {49, 50, 51, -1, 0, 1, 2, 5, 6, 7, 10, 11, 12} <= sell_in
    assert len(cases) == len({json.dumps(c, sort_keys=True) for c in cases})
    r = gr["result"]["cards"]["d5"]
    assert r["cases_checked"] == r["cases_applicable"] > 100  # only backstage passes are checked


@needs_gr
def test_vectors_are_filled_by_the_scripts(gr):
    r = gr["result"]["cards"]["d5"]
    for v in r["test_vectors"]:
        assert set(v["observed"]) == {"new_sell_in", "new_quality"}
        assert set(v["notation_result"]) == {"new_quality"}
        assert v["passed"] is True
    inv = gr["result"]["cards"]["d7"]["test_vectors"][0]
    assert inv["notation_result"] == {"holds": True} and inv["passed"] is True


# ── planted faults, each caught by the right gate ──────────────────────────────────────


@needs_gr
def test_lines_outside_the_symbol_fail_e2(gr):
    card = _card(gr, "Daily sell-in countdown")
    card["source"]["lines"] = {"start": 5, "end": 25}
    r = _check(gr, card)
    assert failed_gates(r) == ["E2"]
    assert "outside GildedRose.update_quality (8–36)" in r["gates"]["E2"]["messages"][0]


@needs_gr
def test_unknown_candidate_fails_e3(gr):
    card = _card(gr, "Daily sell-in countdown")
    card["covers_candidates"].append(f"{GR_PATH}:GildedRose.update_quality:14")
    r = _check(gr, card)
    assert failed_gates(r) == ["E3"]


@needs_gr
def test_unknown_name_fails_e4(gr):
    card = _card(gr, "Normal item quality degradation")
    card["logic"]["rules"][0]["when"] = "qualty <= 0"
    r = _check(gr, card)
    assert failed_gates(r) == ["E4"]
    assert "qualty" in r["gates"]["E4"]["messages"][0]
    assert r["gates"]["E7"]["passed"] is None and not r["passed"]


@needs_gr
def test_dependency_cycle_fails_e5(gr):
    category = _card(gr, "Item category by exact name")
    countdown = _card(gr, "Daily sell-in countdown")
    category["depends_on"] = [countdown["draft_ref"]]
    r = _check(gr, countdown, {category["draft_ref"]: category})
    assert failed_gates(r) == ["E5"]
    assert "dependency cycle" in r["gates"]["E5"]["messages"][0]


@needs_gr
def test_unknown_dependency_fails_e5(gr):
    card = _card(gr, "Daily sell-in countdown")
    card["depends_on"] = ["GR-R099"]
    r = _check(gr, card)
    assert "E5" in failed_gates(r)


@needs_gr
def test_vector_with_unknown_input_fails_e6(gr):
    card = _card(gr, "Daily sell-in countdown")
    card["test_vectors"].append({"inputs": {"itemname": "Aged Brie", "sell_in": 1, "quality": 1}})
    r = _check(gr, card)
    assert failed_gates(r) == ["E6"]
    assert any("unknown input(s) ['itemname']" in m for m in r["gates"]["E6"]["messages"])


@needs_gr
def test_too_few_or_mistyped_vectors_fail_e6(gr):
    card = _card(gr, "Daily sell-in countdown")
    card["test_vectors"] = card["test_vectors"][:2]
    card["test_vectors"][0]["inputs"] = {**card["test_vectors"][0]["inputs"], "sell_in": "5"}
    r = _check(gr, card)
    assert "E6" in failed_gates(r)
    msgs = " ".join(r["gates"]["E6"]["messages"])
    assert "at least 3" in msgs and "is not of type int" in msgs


@needs_gr
def test_off_by_one_boundary_fails_e7_with_mismatches(gr):
    card = _card(gr, "Backstage pass quality by days to concert")
    rules = card["logic"]["rules"]
    assert rules[2]["when"] == "sell_in <= 5"
    rules[2]["when"] = "sell_in < 5"
    r = _check(gr, card)
    assert failed_gates(r) == ["E7"]
    assert 0 < len(r["mismatches"]) <= 5 and r["mismatch_count"] >= len(r["mismatches"])
    for m in r["mismatches"]:
        assert set(m) == {"inputs", "code_output", "notation_output"}
        assert m["inputs"]["sell_in"] == 5
        assert m["inputs"]["item_name"] == "Backstage passes to a TAFKAL80ETC concert"
        assert m["notation_output"]["new_quality"] != m["code_output"]["new_quality"]


@needs_gr
def test_broken_invariant_fails_e7(gr):
    card = _card(gr, "Quality is never raised above 50")
    card["logic"]["holds"] = "new_quality <= 50"  # false for items that start above 50
    r = _check(gr, card)
    assert failed_gates(r) == ["E7"]
    assert all(m["notation_output"] == {"holds": False} for m in r["mismatches"])


@needs_gr
def test_missing_disposition_is_reported(gr):
    disp = gr_dispositions(gr["cards"], gr["facts"])
    dropped = disp.pop(5)["candidate_id"]
    res = check_dispositions(gr["cards"], disp, gr["facts"], gr["ctx"].registry)
    assert not res["passed"]
    assert res["missing"] == [dropped]
    assert f"{dropped}: no disposition" in res["messages"]


@needs_gr
def test_disposition_references_and_reasons(gr):
    cands = [c["id"] for c in gr["facts"]["candidates"]]
    registry = {**gr["ctx"].registry,
                "GR-R001": {"id": "GR-R001", "status": "approved"},
                "GR-R002": {"id": "GR-R002", "status": "in_review"}}
    good = [{"candidate_id": cands[0], "decision": "covered_by_frozen", "frozen_id": "GR-R001"},
            {"candidate_id": cands[1], "decision": "not_a_rule", "reason": "plumbing"},
            {"candidate_id": cands[2], "decision": "not_a_rule", "reason": "dead_code: the branch can't run"},
            {"candidate_id": cands[3], "decision": "not_a_rule", "reason": "duplicate_of:d3"}]
    good += [{"candidate_id": c, "decision": "rule", "card_ref": "d1"} for c in cands[4:]]
    assert check_dispositions(gr["cards"], good, gr["facts"], registry)["passed"]

    bad = copy.deepcopy(good)
    bad[0]["frozen_id"] = "GR-R002"            # not approved
    bad[1]["reason"] = "not important"          # not a listed reason
    bad[3]["reason"] = "duplicate_of:d99"       # no such card
    bad[4]["card_ref"] = "d42"                  # no such card
    bad.append(dict(bad[5]))                    # two dispositions for one candidate
    msgs = check_dispositions(gr["cards"], bad, gr["facts"], registry)["messages"]
    assert len(msgs) == 5
    assert any("GR-R002" in m and "not an approved card" in m for m in msgs)
    assert any("'not important'" in m for m in msgs)
    assert any("d99" in m for m in msgs) and any("d42" in m for m in msgs)
    assert any("2 dispositions" in m for m in msgs)


# ── comparison rules and the harness, on a small fake adapter ──────────────────────────


def test_same_value():
    assert same_value(3, 3) and not same_value(3, 4)
    assert same_value(0.1 + 0.2, 0.3) and not same_value(1.0, 1.001)
    assert same_value(None, None) and not same_value(None, 0) and not same_value(0, None)
    assert same_value("a", "a") and not same_value("1", 1)
    assert not same_value(True, 1)


FAKE_ADAPTER = '''
import os, sys, time
REPO_KEY = "FK"
INPUTS = {"x": {"type": "int", "term": "x"}}
OUTPUTS = {"y": {"type": "int", "term": "y"}}
DOMAIN = {"x": [0, 1, 2, 3]}
def load(root):
    pass
def run_case(inputs):
    x = inputs["x"]
    print("noise from the code under test")
    if x == 99:
        time.sleep(30)
    if x == 77:
        return {"y": os.environ.get("ANTHROPIC_API_KEY")}
    return {"y": 10 // x}
'''


@pytest.fixture
def fake(tmp_path):
    adapter = tmp_path / "fake_adapter.py"
    adapter.write_text(textwrap.dedent(FAKE_ADAPTER))
    root = tmp_path / "snap"
    (root / "src").mkdir(parents=True)
    (root / "src/calc.py").write_text("def f(x):\n    return 10 // x\n")
    harness.clear_cache()
    return adapter, root


def test_harness_runs_cases_in_a_subprocess(fake, monkeypatch):
    adapter, root = fake
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-must-not-leak")
    out = harness.run_cases(adapter, root, [{"x": 1}, {"x": 0}, {"x": 77}])
    assert out[0] == {"y": 10}
    assert out[1] == {"__error__": "ZeroDivisionError: integer division or modulo by zero"}
    assert out[2] == {"y": None}  # the worker's environment has no secrets


def test_harness_caches_and_batches(fake, monkeypatch):
    adapter, root = fake
    calls = []
    real = harness._run_batch
    monkeypatch.setattr(harness, "_run_batch", lambda *a: calls.append(len(a[2])) or real(*a))
    cases = [{"x": i} for i in range(1, 8)]
    harness.run_cases(adapter, root, cases, batch_size=3)
    assert calls == [3, 3, 1]
    harness.run_cases(adapter, root, cases + [{"x": 1}])
    assert calls == [3, 3, 1]  # all cached


def test_harness_timeout(fake):
    adapter, root = fake
    out = harness.run_cases(adapter, root, [{"x": 99}], timeout=1)
    assert out[0]["__error__"].startswith("TimeoutError:")


def test_adapter_meta_is_read_without_running_it(tmp_path):
    p = tmp_path / "a.py"
    p.write_text('raise SystemExit("must not run")\nREPO_KEY = "AB"\nINPUTS = {"x": {"type": "int"}}\n'
                 'OUTPUTS = {}\nDOMAIN = {"x": [1]}\n')
    assert harness.load_adapter_meta(p)["REPO_KEY"] == "AB"
    p.write_text('REPO_KEY = "AB"\nINPUTS = make()\nOUTPUTS = {}\nDOMAIN = {}\n')
    with pytest.raises(harness.HarnessError, match="literal"):
        harness.load_adapter_meta(p)


def test_sampling_over_2000_keeps_agent_vectors_and_is_deterministic():
    meta = {"INPUTS": {"a": {"type": "str"}, "b": {"type": "str"}},
            "DOMAIN": {"a": [f"a{i}" for i in range(60)], "b": [f"b{i}" for i in range(60)]}}
    agent = [{"inputs": {"a": "zz", "b": "zz"}}]
    card = {"source": {"lines": {"start": 1, "end": 1}}}
    one = harness.build_cases(card, meta, {"constants": []}, agent)
    two = harness.build_cases(card, meta, {"constants": []}, agent)
    assert len(one) == 2000 and one == two and one[0] == {"a": "zz", "b": "zz"}


def _fake_card(then_zero):
    return {"schema_version": "1.0", "draft_ref": "d1", "status": "draft", "name": "Ten divided by x",
            "type": "Calculation", "statement": "Ten is divided by x, rounded down.",
            "inputs": [{"name": "x", "term": "x", "type": "int"}],
            "outputs": [{"name": "y", "term": "y", "type": "int"}],
            "logic": {"kind": "decision", "hit_policy": "first",
                      "rules": [{"when": "x == 0", "then": {"y": then_zero}},
                                {"otherwise": True, "then": {"y": "10 // x"}}]},
            "depends_on": [],
            "source": {"path": "src/calc.py", "symbol": "f", "lines": {"start": 1, "end": 2}},
            "covers_candidates": ["src/calc.py:f:2"],
            "test_vectors": [{"inputs": {"x": v}} for v in (0, 1, 2)]}


def test_expected_error_matches_only_the_same_exception(fake):
    adapter, root = fake
    facts = facts_for_file(root, "src/calc.py")
    ctx = EvidenceContext(facts=facts, snapshot_root=root, adapter_path=adapter,
                          meta=harness.load_adapter_meta(adapter))
    ok = check_card(_fake_card("'error:ZeroDivisionError'"), ctx)
    assert ok["passed"], ok["gates"]
    wrong_type = check_card(_fake_card("'error:ValueError'"), ctx)
    assert failed_gates(wrong_type) == ["E7"]
    not_expected = check_card(_fake_card("0"), ctx)
    assert failed_gates(not_expected) == ["E7"]
    assert not_expected["mismatches"][0]["code_output"]["__error__"].startswith("ZeroDivisionError")


def test_e6_missing_input_message_explains_why():
    from scripts.check_evidence import _e6
    meta = {"INPUTS": {"a": {"type": "int"}, "b": {"type": "int"}}, "OUTPUTS": {}, "DOMAIN": {}}
    ctx = EvidenceContext(facts={}, snapshot_root=Path("."), adapter_path=Path("."), meta=meta)
    card = {"test_vectors": [{"inputs": {"a": 1}}] * 3}
    gate = _e6(card, ctx)
    assert gate["passed"] is False
    assert gate["messages"][0] == (
        "vector 1: missing input(s) ['b']. Give every adapter input a value, even "
        "inputs this card doesn't read: the check runs the real code on each vector")
