"""evaluate_run on the tiny TY repo (fixtures from test_build_run), plus answer-key isolation."""
import copy
import re
import subprocess
from pathlib import Path

import pytest
from test_build_run import GOOD, UTIL_ANSWER, Scripted, shop_answer

from scripts import build_run, evaluate_run, jsonio
from scripts import store_manager as sm

ROOT = Path(__file__).resolve().parents[1]
BULK = {"kind": "decision", "hit_policy": "first", "define": {"u": "5 if kind == 'tea' else 3"},
        "rules": [{"when": "qty >= 10", "then": {"total": "u * qty - qty"}},
                  {"otherwise": True, "then": {"total": "u * qty"}}]}
UNIT = {"kind": "classification", "hit_policy": "first",
        "rules": [{"when": "kind == 'tea'", "then": {"unit": "5"}},
                  {"otherwise": True, "then": {"unit": "3"}}]}
KEY = {"rules": [{"key": "TY-K01", "name": "Bulk discount", "path": "src/shop.py", "anchor_lines": [7, 8],
                  "logic": BULK},
                 {"key": "TY-K02", "name": "Unit price by kind", "path": "src/shop.py", "anchor_lines": [5],
                  "logic": UNIT},
                 {"key": "TY-K03", "name": "Something in util", "path": "src/util.py", "anchor_lines": [3],
                  "logic": {"kind": "calculation", "result": {"shown": "1"}}}],
       "not_rules": [{"path": "src/util.py", "lines": [1, 4], "why": "display"}]}


def test_metrics_for_a_run(ty):
    cfg, _ = ty
    assert build_run.run("TY", 1, client=Scripted(GOOD), cfg=cfg, out=lambda s: None) == 0
    saved = jsonio.load(sm.run_dir("TY-run-001") / "metrics.json")  # step 11, committed with finish_run
    assert saved["status"] == "completed" and saved["answer_key"] is None
    status = subprocess.run(["git", "status", "--porcelain"], cwd=sm.store_root(), capture_output=True,
                            text=True, check=True).stdout
    assert status == ""

    m = evaluate_run.evaluate("TY", "TY-run-001", answer_key=KEY, cfg=cfg)
    assert m["coverage"] == {"rate": 1.0, "covered": 7, "candidates": 7, "settled_in_code": 2, "missing": []}
    assert m["evidence"]["first_try"] == 0.0 and m["evidence"]["after_retry"] == 1.0  # E7 bug, then fixed
    assert m["cards"]["by_type"] == {"Calculation": 1}
    assert m["llm"]["llm_calls"] == 3 and m["llm"]["llm_requests"] == 3
    span = m["answer_key"]["span"]
    assert span["recall"] == round(2 / 3, 4) and span["precision"] == 1.0
    assert span["too_coarse"] == {"TY-R001": ["TY-K01", "TY-K02"]}
    assert span["unmatched_key_rules"] == [{"key": "TY-K03", "name": "Something in util"}]
    one = m["answer_key"]["one_to_one"]
    assert one["pairs"] == {"TY-R001": {"key": "TY-K01", "jaccard": 0.5}}
    assert one["recall"] == round(1 / 3, 4) and one["precision"] == 1.0
    beh = m["answer_key"]["behaviour"]  # D44: same predictions on the 6 common inputs as TY-K01
    assert beh["cases"] == 6 and beh["pairs"] == {"TY-R001": {"key": "TY-K01", "jaccard": 1.0}}
    assert [r["key"] for r in beh["unmatched_key_rules"]] == ["TY-K02", "TY-K03"]
    assert m["sme"] == {"rate": None, "reviewed": 0, "approved": 0, "edited": 0, "rejected": 0}

    sm.record_review("TY-R001", "sme1", "reject", tags=["wrong_logic"], notes="x")
    assert evaluate_run.evaluate("TY", "TY-run-001", answer_key=KEY, cfg=cfg)["sme"]["rate"] == 1.0
    text = evaluate_run.render({**m, "caveats": ["a well-known kata: an upper bound"]})
    assert "Recall (one-to-one)" in text
    assert text.rstrip().endswith("Caveat: a well-known kata: an upper bound")


def test_cards_touching_only_not_rules(ty):
    cfg, _ = ty
    util = copy.deepcopy(UTIL_ANSWER)
    card = shop_answer()["cards"][0]
    card.update(name="Show a total", covers_candidates=["src/util.py:show:2"],
                source={"path": "src/util.py", "symbol": "show", "lines": {"start": 2, "end": 4}})
    util["cards"] = [card]
    util["dispositions"] = [{"candidate_id": "src/util.py:show:2", "decision": "rule", "card_ref": "d1"}]
    cards = [evaluate_run._summary(card, "X1", None, "in_review")]
    s = evaluate_run.answer_key_scores(cards, {**KEY, "rules": KEY["rules"][:2]}, "span")
    assert s["cards_touching_only_not_rules"] == [{"card": "X1", "not_rules": ["display"]}]


def test_stability_between_two_runs(ty):
    cfg, _ = ty
    same = {**GOOD, ("src/shop.py", 1): shop_answer()}
    for _ in range(2):
        assert build_run.run("TY", 1, mode="stability", client=Scripted(same), cfg=cfg,
                             out=lambda s: None) == 0
    c = evaluate_run.compare("TY-run-001", "TY-run-002", cfg=cfg)
    assert c["stability"] == 1.0 and c["only_in_a"] == c["only_in_b"] == []
    assert c["behaviour"]["stability"] == 1.0

    moved = shop_answer()  # same candidates, the span ends a line earlier: a different binding key
    moved["cards"][0]["source"]["lines"]["end"] = 8
    assert build_run.run("TY", 1, mode="stability", client=Scripted({**same, ("src/shop.py", 1): moved}),
                         cfg=cfg, out=lambda s: None) == 0
    c = evaluate_run.compare("TY-run-001", "TY-run-003", cfg=cfg)
    assert c["stability"] == 0.0 and c["stability_counts"] == [0, 2]
    assert c["candidate_set_stability"] == 1.0
    # D44: the moved card behaves exactly the same on the common inputs
    assert c["behaviour"]["stability"] == 1.0
    assert c["behaviour"]["prediction_agreement"]["total"]["rate"] == 1.0
    assert [x["end"] for x in c["only_in_a"]] == [9] and [x["end"] for x in c["only_in_b"]] == [8]
    assert "0.0%" in evaluate_run.render_compare(c)
    # D44 refinement: compared only where both apply, on the outputs both give
    assert c["behaviour"]["refined_pairs"] == [{"a": "d1", "b": "d1", "agreement": 1.0, "cases": 6,
                                                "outputs": ["total"]}]
    # D48: the moved card would keep its identity, by behaviour (binding key differs)
    d = c["behaviour"]["identity_d48"]
    assert (d["by_binding_key"], d["by_behaviour"], d["new"]) == (0, 1, 0)
    assert d["matches"] == [{"b": "d1", "a": "d1", "by": "behaviour", "agreement": 1.0, "cases": 6}]
    assert "Cards matched by D48 identity (TY-run-003 over TY-run-001): 1/1 keep an ID" \
        in evaluate_run.render_compare(c)
    same_run = evaluate_run.compare("TY-run-001", "TY-run-002", cfg=cfg)["behaviour"]["identity_d48"]
    assert (same_run["by_binding_key"], same_run["by_behaviour"]) == (1, 0)

    assert evaluate_run.main(["--repo", "TY", "--compare", "TY-run-001", "TY-run-003"]) == 0
    saved = jsonio.load(sm.run_dir("TY-run-003") / "compare-TY-run-001.json")
    assert "error" in saved["behaviour"]  # the CLI has no TY repo config: reported, not fatal
    assert (sm.run_dir("TY-run-003") / "compare-TY-run-001.json").exists()
    log = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=sm.store_root(), capture_output=True,
                         text=True, check=True).stdout
    assert log.startswith("evaluate_run TY-run-003 compare-TY-run-001.json")
    with pytest.raises(sm.StoreError, match="evaluation file"):
        sm.save_evaluation("TY-run-003", "notes.json", {})


def test_only_evaluate_run_reads_answer_keys_and_no_prompt_reads_evaluations():
    """CLAUDE.md rule 5: scripts/evaluate_run.py is the only script that loads an answer key, and
    nothing that builds prompts or calls an LLM touches a run's evaluation files."""
    for p in sorted((ROOT / "scripts").glob("*.py")):
        text = p.read_text(encoding="utf-8")
        if p.name != "evaluate_run.py":
            assert "load_answer_key" not in text, p.name
            assert not re.search(r"\[[\"']answer_key[\"']\]", text), p.name  # never dereferenced
    for name in ("prompts.py", "llm_client.py"):
        text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        assert "evaluate_run" not in text and "metrics" not in text and "compare-" not in text, name
    for folder in ("agents", "skills"):
        for p in (ROOT / folder).rglob("*"):
            if p.suffix in (".md", ".json"):
                assert "answer-keys/" not in p.read_text(encoding="utf-8"), p


def test_d48_identity_in_a_normal_run(ty):
    """A redraft whose span moved keeps its ID when it behaves the same (DECISIONS D48)."""
    cfg, _ = ty
    same = {**GOOD, ("src/shop.py", 1): shop_answer()}
    assert build_run.run("TY", 1, client=Scripted(same), cfg=cfg, out=lambda s: None) == 0
    first = sm.get_card("TY-R001")
    moved = shop_answer()
    moved["cards"][0]["source"]["lines"]["end"] = 8
    assert build_run.run("TY", 1, client=Scripted({**same, ("src/shop.py", 1): moved}), cfg=cfg,
                         out=lambda s: None) == 0
    card = sm.get_card("TY-R001")
    assert card["binding_key"] != first["binding_key"] and card["version"] == "0.2.0"
    assert card["history"][-1]["identity"] == {"matched_by": "behaviour", "agreement": 1.0, "cases": 6,
                                               "previous_binding_key": first["binding_key"]}
    assert first["history"][-1]["identity"] == {"matched_by": "new"}
    assert [c["id"] for c in sm.list_cards("TY")] == ["TY-R001"]


def test_d48_frozen_cards_are_not_matched_by_behaviour(ty):
    cfg, _ = ty
    same = {**GOOD, ("src/shop.py", 1): shop_answer()}
    assert build_run.run("TY", 1, client=Scripted(same), cfg=cfg, out=lambda s: None) == 0
    sm.record_review("TY-R001", "sme1", "approve")
    seen = []

    def identity(drafts, candidates, existing):
        seen.append(sorted(candidates))
        return {}

    run = sm.start_run("TY", 1)
    draft = {k: v for k, v in sm.get_card("TY-R001").items()
             if k not in ("id", "version", "status", "binding_key", "history", "evidence", "review")}
    draft["draft_ref"] = "d1"
    draft["source"] = {**draft["source"], "span_hash": "sha256:" + "0" * 64}  # the span moved
    mapping = sm.save_drafts(run, "src/shop.py", [draft], [], {"d1": {"passed": True}},
                             identity=identity)
    assert seen == [] and mapping == {"d1": "TY-R002"}  # no candidate left: a new card


def test_lineage_finds_a_merge_and_the_matching_split():
    """D50 measurement: an intermediate card in run A is folded into a card of run B."""
    from scripts.behaviour import value_table
    cases = [{"x": x, "kind": k} for x in range(6) for k in ("p", "q")]
    kind = {"logic": {"kind": "classification", "hit_policy": "first",
                      "rules": [{"when": "kind == 'p'", "then": {"cat": "'p'"}},
                                {"otherwise": True, "then": {"cat": "'q'"}}]}}
    flag = {"logic": {"kind": "calculation", "result": {"big": "x > 2"}}}
    a = {"K": kind, "F": flag,
         "C": {"depends_on": ["K", "F"],
               "logic": {"kind": "calculation", "applies_when": "cat == 'p'",
                         "result": {"y": "x * 2 if big else x"}}}}
    b = {"k": kind,
         "c": {"depends_on": ["k"],
               "logic": {"kind": "calculation", "applies_when": "cat == 'p'", "define": {"big": "x > 2"},
                         "result": {"y": "x * 2 if big else x"}}}}

    def tables(reg):
        return {r: value_table(reg, r, cases, [{}] * len(cases), ["y"]) for r in reg}

    ab = evaluate_run.lineage_from_tables(a, tables(a), b, tables(b))
    assert ab["merges"] == [{"into_b": "c", "from_a": ["C", "F"], "cases": 6}]
    assert ab["b_from_a"]["k"] == {"card": "K", "group": ["K"], "cases": 12}
    assert ab["splits"] == [] and ab["unexplained_a"] == ab["unexplained_b"] == []
    ba = evaluate_run.lineage_from_tables(b, tables(b), a, tables(a))
    assert ba["splits"] == [{"a": "c", "into_b": ["C", "F"], "cases": 6}] and ba["merges"] == []
    b["c"]["logic"]["result"] = {"y": "x * 3 if big else x"}  # different logic: nothing reproduces it
    diff = evaluate_run.lineage_from_tables(a, tables(a), b, tables(b))
    assert diff["merges"] == [] and diff["unexplained_a"] == ["C", "F"] and diff["unexplained_b"] == ["c"]
