import copy
import hashlib
import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

from scripts import store_manager as sm

ROOT = Path(__file__).resolve().parents[1]
DECISION = json.loads((ROOT / "skills/examples/example-decision.json").read_text())
PASS = {"passed": True, "cases_checked": 12, "mismatches": [],
        "gates": {f"E{i}": {"passed": True, "messages": []} for i in range(1, 8)}}
FAIL = {"passed": False, "cases_checked": 12, "mismatches": [{"inputs": {}}],
        "gates": {**PASS["gates"], "E7": {"passed": False, "messages": ["3 mismatches"]}}}


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("STORE_DIR", str(tmp_path / "store"))
    sm.init_store()
    sm.register_repo({"key": "XX", "name": "Test repo", "commit": "a" * 40, "answer_key": "secret.yaml"})
    return tmp_path / "store"


def git(*args):
    r = subprocess.run(["git", *args], cwd=sm.store_root(), capture_output=True, text=True, check=True)
    return r.stdout


def commits():
    return int(git("rev-list", "--count", "HEAD"))


def head_files():
    return set(git("show", "--name-only", "--format=", "HEAD").split())


def head_message():
    return git("log", "-1", "--format=%s").strip()


def span(code):
    return "sha256:" + hashlib.sha256(code.encode()).hexdigest()


def draft(ref="d1", path="src/app.py", symbol="Svc.run", start=10, end=20, code="v1", **over):
    card = copy.deepcopy(DECISION)
    card["draft_ref"] = ref
    card["source"] = {"path": path, "symbol": symbol, "lines": {"start": start, "end": end},
                      "span_hash": span(code), "repo_key": "XX", "commit": "a" * 40, "language": "python"}
    card["covers_candidates"] = [f"{path}:{symbol}:{start}"]
    card.update(over)
    return card


def save(run_id, *cards, evidence=None):
    path = cards[0]["source"]["path"]
    disp = [{"candidate_id": cid, "decision": "rule", "card_ref": c["draft_ref"]}
            for c in cards for cid in c["covers_candidates"]]
    ev = evidence if evidence is not None else {c["draft_ref"]: PASS for c in cards}
    return sm.save_drafts(run_id, path, list(cards), disp, ev)


# ── IDs and drafts ─────────────────────────────────────────────────────────────────────


def test_ids_by_binding_key(store):
    r1 = sm.start_run("XX", 1)
    assert r1 == "XX-run-001"
    assert save(r1, draft("d1")) == {"d1": "XX-R001"}
    sm.finish_run(r1, "completed")

    r2 = sm.start_run("XX", 1)
    m = save(r2, draft("d1"), draft("d2", start=30, end=40, code="v2"))
    assert m == {"d1": "XX-R001", "d2": "XX-R002"}
    card = sm.get_card("XX-R001")
    assert card["version"] == "0.2.0"
    assert card["status"] == "in_review"
    cov = hashlib.sha256(b"0").hexdigest()[:8]  # covers line 10 = offset 0 from lines.start
    assert card["binding_key"] == f"src/app.py::Svc.run::{span('v1')[7:19]}::{cov}"
    assert "draft_ref" not in card
    assert [h["run_id"] for h in card["history"]] == ["XX-run-001", "XX-run-002"]
    assert sm.get_manifest("XX")["next_rule_number"] == 3


def test_redraft_of_reuses_the_id(store):
    r1 = sm.start_run("XX", 1)
    save(r1, draft("d1"))
    sm.record_review("XX-R001", "sme1", "reject", ["wrong_lines"], "too wide")
    r2 = sm.start_run("XX", 1)
    m = save(r2, draft("d1", start=12, end=14, code="narrower", notes="redraft_of: XX-R001"))
    assert m == {"d1": "XX-R001"}
    card = sm.get_card("XX-R001")
    assert (card["status"], card["version"]) == ("in_review", "0.2.0")
    assert "review" not in card
    assert [h["event"] for h in card["history"]] == ["drafted", "review", "drafted"]


def test_depends_on_rewritten_and_evidence_failed(store):
    r1 = sm.start_run("XX", 1)
    m = save(r1, draft("d1"), draft("d2", start=30, end=40, code="v2", depends_on=["d1"]),
             evidence={"d1": PASS, "d2": FAIL})
    assert m == {"d1": "XX-R001", "d2": "XX-R002"}
    c2 = sm.get_card("XX-R002")
    assert c2["depends_on"] == ["XX-R001"]
    assert c2["status"] == "evidence_failed"
    assert c2["evidence"]["gates"]["E7"] is False
    rdir = sm.run_dir(r1)
    assert (rdir / "evidence" / "XX-R002.json").exists()
    disp = json.loads((rdir / "dispositions.json").read_text())["src/app.py"]
    assert {d["card_id"] for d in disp} == {"XX-R001", "XX-R002"}


def test_approved_card_is_never_overwritten(store):
    r1 = sm.start_run("XX", 1)
    save(r1, draft("d1"))
    sm.record_review("XX-R001", "sme1", "approve")
    before = sm.card_path("XX-R001").read_bytes()
    r2 = sm.start_run("XX", 1)
    m = save(r2, draft("d1", statement="A completely different statement from the agent."))
    assert m == {"d1": "XX-R001"}
    assert sm.card_path("XX-R001").read_bytes() == before
    assert "frozen-skipped:XX-R001" in head_message()


def test_same_lines_different_candidates_get_different_ids(store):
    a = draft("d1", start=10, end=30, covers_candidates=["src/app.py:Svc.run:12", "src/app.py:Svc.run:15"])
    b = draft("d2", start=10, end=30, covers_candidates=["src/app.py:Svc.run:21"], name="Another rule")
    assert a["source"] == b["source"]
    assert sm.binding_key(a) != sm.binding_key(b)
    assert sm.binding_key(a).endswith("::" + hashlib.sha256(b"2,5").hexdigest()[:8])
    # order and duplicates of covers_candidates don't matter
    a2 = draft("d1", start=10, end=30, covers_candidates=["src/app.py:Svc.run:15", "src/app.py:Svc.run:12",
                                                           "src/app.py:Svc.run:15"])
    assert sm.binding_key(a2) == sm.binding_key(a)

    r1 = sm.start_run("XX", 1)
    assert save(r1, a, b) == {"d1": "XX-R001", "d2": "XX-R002"}
    r2 = sm.start_run("XX", 1)
    assert save(r2, dict(b, draft_ref="d1")) == {"d1": "XX-R002"}  # re-saved alone: keeps its own ID
    r3 = sm.start_run("XX", 1)
    assert save(r3, dict(b, draft_ref="d1"), dict(a, draft_ref="d2")) == {"d1": "XX-R002", "d2": "XX-R001"}
    assert sm.lint("XX") == []


def test_not_run_evidence_never_counts_as_passed(store):
    assert sm.evidence_state({"passed": None, "reason": "demo: no code snapshot"}) == "not_run"
    assert sm.evidence_state({"passed": False}) == "failed"
    assert sm.evidence_state({}) == "failed"
    assert sm.evidence_state(None) == "failed"
    assert sm.evidence_state({"passed": 1}) == "failed"  # only the boolean True counts
    assert sm.evidence_state({"passed": True}) == "passed"
    r1 = sm.start_run("XX", 1)
    with pytest.raises(sm.StoreError, match="not run"):  # a real repo can't skip the check
        save(r1, draft("d1"), evidence={"d1": {"passed": None, "reason": "skipped"}})
    assert sm.list_cards("XX") == []
    cid = _one_in_review()
    with pytest.raises(sm.StoreError, match="evidence"):
        sm.record_review(cid, "sme1", "approve_with_edits", edited_card=sm.get_card(cid),
                         evidence={"passed": None})


def test_stability_mode_writes_nothing_to_cards(store):
    r1 = sm.start_run("XX", 1)
    save(r1, draft("d1"))
    cards_before = sorted(p.name for p in (store / "cards" / "XX").iterdir())
    manifest_before = sm.manifest_path("XX").read_bytes()
    r2 = sm.start_run("XX", 1, mode="stability")
    m = save(r2, draft("d1"), draft("d2", start=30, end=40, code="v2"))
    assert m == {"d1": "XX-R001", "d2": "d2"}
    assert sorted(p.name for p in (store / "cards" / "XX").iterdir()) == cards_before
    assert sm.manifest_path("XX").read_bytes() == manifest_before
    saved = sm.run_dir(r2) / "cards" / "src/app.py"
    assert json.loads((saved / "d1.json").read_text())["id"] == "XX-R001"
    assert "id" not in json.loads((saved / "d2.json").read_text())


def test_register_repo_keeps_counters_and_drops_answer_key(store):
    r1 = sm.start_run("XX", 1)
    save(r1, draft("d1"))
    m = sm.register_repo({"key": "XX", "name": "Renamed", "files": ["src/app.py"]})
    assert m["next_rule_number"] == 2
    assert m["files"] == ["src/app.py"]
    assert "answer_key" not in m
    assert "secret.yaml" not in sm.manifest_path("XX").read_text()


# ── reviews and versions ───────────────────────────────────────────────────────────────


def _one_in_review():
    r1 = sm.start_run("XX", 1)
    save(r1, draft("d1"))
    return "XX-R001"


def test_invalid_transitions_raise(store):
    cid = _one_in_review()
    sm.record_review(cid, "sme1", "reject", ["wrong_logic"], "no")
    with pytest.raises(sm.InvalidTransition):
        sm.record_review(cid, "sme1", "approve")
    with pytest.raises(sm.InvalidTransition):
        sm.record_review(cid, "sme1", "reject", ["other"])


def test_reject_needs_a_known_tag(store):
    cid = _one_in_review()
    with pytest.raises(sm.StoreError, match="at least one tag"):
        sm.record_review(cid, "sme1", "reject", [], "why")
    with pytest.raises(sm.StoreError, match="unknown tag"):
        sm.record_review(cid, "sme1", "reject", ["looks_odd"])
    assert sm.get_card(cid)["status"] == "in_review"


def test_evidence_failed_cannot_be_approved(store):
    r1 = sm.start_run("XX", 1)
    save(r1, draft("d1"), evidence={"d1": FAIL})
    with pytest.raises(sm.InvalidTransition):
        sm.record_review("XX-R001", "sme1", "approve")


def test_versions_on_approval_and_later_edits(store):
    cid = _one_in_review()
    assert sm.record_review(cid, "sme1", "approve")["version"] == "1.0.0"

    edited = sm.get_card(cid)
    original_when = edited["logic"]["rules"][0]["when"]
    edited["logic"]["rules"][0]["when"] = original_when.replace(" > ", " >= ")
    with pytest.raises(sm.StoreError, match="evidence"):
        sm.record_review(cid, "sme1", "approve_with_edits", edited_card=edited)
    c = sm.record_review(cid, "sme1", "approve_with_edits", notes="boundary is inclusive",
                         edited_card=edited, evidence=PASS)
    assert (c["status"], c["version"]) == ("approved_with_edits", "2.0.0")
    assert c["history"][-1]["previous"]["version"] == "1.0.0"
    assert c["history"][-1]["previous"]["logic"]["rules"][0]["when"] == original_when
    assert c["logic"]["rules"][0]["when"] != original_when

    worded = sm.get_card(cid)
    worded["statement"] = "An order is held when exposure plus order value reaches the limit with tolerance."
    c = sm.record_review(cid, "sme1", "approve_with_edits", edited_card=worded, evidence=PASS)
    assert c["version"] == "2.1.0"

    with pytest.raises(sm.StoreError, match="at least one edit"):
        sm.record_review(cid, "sme1", "approve_with_edits", edited_card=sm.get_card(cid), evidence=PASS)
    bad = sm.get_card(cid)
    bad["type"] = "Nonsense"
    with pytest.raises(sm.StoreError, match="schema"):
        sm.record_review(cid, "sme1", "approve_with_edits", edited_card=bad, evidence=PASS)

    lines = (sm.reviews_path("XX")).read_text().splitlines()
    assert [json.loads(x)["version"] for x in lines] == ["1.0.0", "2.0.0", "2.1.0"]


def test_sme_cannot_change_system_fields_by_editing(store):
    cid = _one_in_review()
    edited = sm.get_card(cid)
    edited["id"] = "XX-R999"
    edited["version"] = "9.9.9"
    edited["source"]["commit"] = "b" * 40
    c = sm.record_review(cid, "sme1", "approve_with_edits", edited_card=edited, evidence=PASS)
    assert (c["id"], c["version"], c["source"]["commit"]) == (cid, "1.0.0", "a" * 40)


def test_moving_source_lines_needs_a_new_span_hash(store):
    cid = _one_in_review()
    sm.record_review(cid, "sme1", "approve")
    edited = sm.get_card(cid)
    edited["source"]["lines"] = {"start": 11, "end": 19}
    with pytest.raises(sm.StoreError, match="span_hash"):
        sm.record_review(cid, "sme1", "approve_with_edits", edited_card=edited, evidence=PASS)
    edited["source"]["span_hash"] = span("v1-narrow")
    c = sm.record_review(cid, "sme1", "approve_with_edits", edited_card=edited, evidence=PASS)
    assert f"::{span('v1-narrow')[7:19]}::" in c["binding_key"]


def test_frozen_and_feedback(store):
    r1 = sm.start_run("XX", 1)
    save(r1, draft("d1"), draft("d2", start=30, end=40, code="v2"))
    sm.record_review("XX-R001", "sme1", "approve")
    sm.record_review("XX-R002", "sme1", "reject", ["wrong_logic"], "the boundary is wrong")
    sm.flag_missed_rule("XX", "src/app.py:Svc.run:55", "sme1", "this is a rule")
    sm.flag_missed_rule("XX", "src/other.py:f:3", "sme1", "other file")
    ff = sm.frozen_and_feedback("XX", "src/app.py")
    assert [f["id"] for f in ff["frozen"]] == ["XX-R001"]
    assert set(ff["frozen"][0]) == {"id", "name", "type", "source", "outputs", "covers_candidates"}
    assert ff["feedback"][0]["id"] == "XX-R002"
    assert ff["feedback"][0]["tags"] == ["wrong_logic"]
    assert ff["feedback"][0]["notes"] == "the boundary is wrong"
    assert "history" not in ff["feedback"][0]["card"]
    assert ff["feedback"][1] == {"candidate_id": "src/app.py:Svc.run:55", "tags": ["missed_rule"],
                                 "notes": "this is a rule"}
    assert sm.frozen_and_feedback("XX", "src/none.py") == {"frozen": [], "feedback": []}


def test_missed_rule_flag_closes_once_a_card_covers_it(store):
    r1 = sm.start_run("XX", 1)
    save(r1, draft("d1"))
    sm.flag_missed_rule("XX", "src/app.py:Svc.run:55", "sme1")
    r2 = sm.start_run("XX", 1)
    save(r2, draft("d1", start=50, end=60, code="v55", covers_candidates=["src/app.py:Svc.run:55"]))
    assert sm.frozen_and_feedback("XX", "src/app.py")["feedback"] == []


# ── commits, artifacts, lock ───────────────────────────────────────────────────────────


def test_each_committing_call_adds_exactly_one_commit(store):
    n = commits()
    r1 = sm.start_run("XX", 1)
    assert commits() == n + 1 and head_message() == "start_run XX-run-001 by system:runner"

    sm.save_run_artifact(r1, "facts/src/app.py.json", {"candidates": []})
    sm.save_run_artifact(r1, "llm/001.json", {"model": "m"})
    assert commits() == n + 1
    assert "?? runs/XX/XX-run-001/llm/001.json" in git("status", "--porcelain", "--untracked-files=all")

    save(r1, draft("d1"))
    assert commits() == n + 2
    assert {"runs/XX/XX-run-001/facts/src/app.py.json", "runs/XX/XX-run-001/llm/001.json",
            "cards/XX/XX-R001.json"} <= head_files()
    assert head_message() == "save_drafts XX-R001 (XX-run-001 src/app.py) by system:runner"

    sm.save_run_artifact(r1, "extraction/src/b.py.attempt1.json", {"cards": []})
    assert commits() == n + 2
    sm.finish_run(r1, "completed", {"cards": 1})
    assert commits() == n + 3
    assert "runs/XX/XX-run-001/extraction/src/b.py.attempt1.json" in head_files()
    assert git("status", "--porcelain") == ""

    sm.record_review("XX-R001", "sme1", "approve")
    assert commits() == n + 4 and head_message() == "record_review:approve XX-R001 by sme1:sme"
    sm.flag_missed_rule("XX", "src/app.py:Svc.run:55", "sme1")
    assert commits() == n + 5
    sm.regenerate("XX")
    assert commits() == n + 6
    sm.register_repo({"key": "XX", "name": "again"})
    assert commits() == n + 7
    assert not (store / ".lock").exists()


def test_artifact_paths_stay_inside_the_run(store):
    r1 = sm.start_run("XX", 1)
    for bad in ("../escape.json", "/abs.json", "run.json", ""):
        with pytest.raises(sm.StoreError):
            sm.save_run_artifact(r1, bad, {})


def test_lock_blocks_other_writers(store, monkeypatch):
    monkeypatch.setattr(sm, "LOCK_TIMEOUT", 0.2)
    (store / ".lock").write_text("1234\n")
    with pytest.raises(sm.StoreLocked):
        sm.start_run("XX", 1)
    (store / ".lock").unlink()
    sm.start_run("XX", 1)
    assert not (store / ".lock").exists()


def test_init_is_idempotent_and_ignores_the_lock(store):
    n = commits()
    sm.init_store()
    assert commits() == n
    assert ".lock" in (store / ".gitignore").read_text()


# ── lint and generated views ───────────────────────────────────────────────────────────


def test_lint_reports_cycle_missing_dependency_and_duplicate_binding(store):
    r1 = sm.start_run("XX", 1)
    save(r1,
         draft("d1", depends_on=["d2"]),
         draft("d2", start=30, end=40, code="v2", depends_on=["d1"]),
         draft("d3", start=50, end=60, code="v3", depends_on=["XX-R099"]),
         draft("d4", start=50, end=60, code="v3", name="Same span, different rule"))
    problems = sm.lint("XX")
    assert "dependency cycle: XX-R001 -> XX-R002 -> XX-R001" in problems
    assert "XX-R003: depends_on XX-R099 does not exist" in problems
    assert any(p.startswith("duplicate binding_key") and "XX-R003, XX-R004" in p for p in problems)


def test_regenerate_writes_all_four_outputs(store):
    r1 = sm.start_run("XX", 1)
    sm.save_run_artifact(r1, "facts/src/app.py.json", {"candidates": [
        {"id": "src/app.py:Svc.run:10", "kinds": ["condition"]},
        {"id": "src/app.py:Svc.run:30", "kinds": ["condition"]},
        {"id": "src/app.py:Svc.run:99", "kinds": ["calculation"]}]})
    save(r1, draft("d1"), draft("d2", start=30, end=40, code="v2", depends_on=["d1"]))
    out = sm.regenerate("XX")
    assert set(out) == {"rules_md", "coverage_md", "graph_json", "search_sqlite"}
    assert all(p.exists() for p in out.values())

    md = out["rules_md"].read_text()
    for cid in ("XX-R001", "XX-R002"):
        assert f"## {cid}: " in md
    assert "| **Feeds** | XX-R002 |" in md
    assert "XX_R001 --> XX_R002" in md
    assert "1. WHEN `exposure_amt + order_value > limit_with_tolerance AND NOT on_override_list` THEN" in md
    assert "2. OTHERWISE **hold_flag** = `'RELEASE'`" in md
    assert "E7 compared the notation with the real code on 12 cases" in md

    cov = out["coverage_md"].read_text()
    assert "| `src/app.py:Svc.run:99` | calculation | **MISSING** | — |" in cov
    assert "| `src/app.py:Svc.run:10` | condition | rule | XX-R001 |" in cov

    graph = json.loads(out["graph_json"].read_text())
    assert [n["id"] for n in graph["nodes"]] == ["XX-R001", "XX-R002"]
    assert graph["edges"] == [{"from": "XX-R001", "to": "XX-R002"}]

    con = sqlite3.connect(out["search_sqlite"])
    hits = con.execute("SELECT id FROM cards WHERE cards MATCH 'credit' ORDER BY id").fetchall()
    con.close()
    assert hits == [("XX-R001",), ("XX-R002",)]


def test_demo_seed_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("STORE_DIR", str(tmp_path / "store"))
    assert sm.main(["init"]) == 0
    assert sm.main(["demo-seed"]) == 0
    statuses = {c["id"]: c["status"] for c in sm.list_cards("DEMO")}
    assert statuses == {"DEMO-R001": "approved", "DEMO-R002": "rejected", "DEMO-R003": "in_review"}
    assert commits() == 10  # init, register, start, 3 × save_drafts, finish, approve, reject, regenerate
    assert sm.lint("DEMO") == []
    for c in sm.list_cards("DEMO"):  # demo cards: evidence not run, never passed
        assert c["evidence"]["passed"] is None
        assert c["evidence"]["reason"] == "demo: no code snapshot"
        assert sm.evidence_passed(c) is False
    queue = sm.review_queue("DEMO")
    assert [(q["id"], q["evidence_state"]) for q in queue] == [("DEMO-R003", "not_run")]
    rules_md = (sm.generated_dir("DEMO") / "rules.md").read_text()
    assert "Evidence check **not run** (demo: no code snapshot)" in rules_md
    assert (sm.generated_dir("DEMO") / "rules.md").exists()
    assert sm.main(["demo-seed"]) == 2  # refuses to seed twice


def test_update_run_saves_progress_and_commits_only_on_pause(store):
    run_id = sm.start_run("XX", 1)
    n = commits()
    sm.update_run(run_id, {"files": {"a.py": {"cards": 1}}, "pending": None})
    assert commits() == n and sm.get_run(run_id)["files"] == {"a.py": {"cards": 1}}
    sm.update_run(run_id, {"status": "waiting_for_handoff"}, commit_op="pause_run")
    assert commits() == n + 1 and head_message().startswith(f"pause_run {run_id} waiting_for_handoff")
    with pytest.raises(sm.StoreError, match="can't be changed"):
        sm.update_run(run_id, {"run_id": "XX-run-009"})
    with pytest.raises(sm.StoreError, match="finish_run"):
        sm.update_run(run_id, {"status": "completed"})
    sm.finish_run(run_id, "completed")
    with pytest.raises(sm.StoreError, match="already completed"):
        sm.update_run(run_id, {"pending": None})


def test_ds_store_is_never_committed(store):
    run_id = sm.start_run("XX", 1)
    (sm.run_dir(run_id) / ".DS_Store").write_bytes(b"\0\0junk")
    sm.finish_run(run_id, "completed")
    assert ".DS_Store" not in git("ls-files")


def test_define_order_survives_storage(tmp_path):
    from scripts import jsonio
    from scripts.notation import Evaluator
    card = {"logic": {"kind": "calculation", "define": {"b": "1", "a": "b + 1"}, "result": {"y": "a"}}}
    jsonio.dump(card, tmp_path / "c.json")
    assert Evaluator({"c": jsonio.load(tmp_path / "c.json")}).run("c", {}) == {"y": 2}
