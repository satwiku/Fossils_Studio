"""Loop A end to end on a tiny hand-made repo (key TY), offline.

The scripted client answers like an agent would (attempt 1 has a boundary bug, the retry fixes it)
and records fixtures; `LLM_PROVIDER=fake` then replays them in fresh Stores.
"""
import copy
import json
import textwrap

import pytest

from scripts import build_run, harness, jsonio, prompts
from scripts import store_manager as sm
from scripts.llm_client import INSTRUCTION, LLMClient, request_key, save_fixture
from scripts.snapshot_repo import snapshot

COMMIT = "2" * 40

SHOP = '''\
BULK_QTY = 10


def price(kind, qty):
    unit = 5 if kind == "tea" else 3
    total = unit * qty
    if qty >= BULK_QTY:
        total = total - qty
    return total
'''
UTIL = '''\
def show(value):
    if value is None:
        return ""
    return f"Total: {value}"


if __name__ == "__main__":
    print(show(3))
'''
CLI = '''\
import sys

if '__main__' == __name__:  # entry point only
    sys.exit(0)
'''
ADAPTER = '''
import importlib.util
from pathlib import Path
REPO_KEY = "TY"
INPUTS = {"kind": {"type": "str", "term": "product kind"}, "qty": {"type": "int", "term": "quantity"}}
OUTPUTS = {"total": {"type": "int", "term": "total price"}}
DOMAIN = {"kind": ["tea", "cake"], "qty": [0, 1, 5]}
_m = None
def load(root):
    global _m
    spec = importlib.util.spec_from_file_location("ty_shop", Path(root) / "src" / "shop.py")
    _m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(_m)
def run_case(inputs):
    return {"total": _m.price(inputs["kind"], inputs["qty"])}
'''
SHOP_CANDS = [f"src/shop.py:price:{n}" for n in (5, 6, 7, 8)]


def shop_card(bulk_test="qty >= 10"):
    return {
        "draft_ref": "d1", "schema_version": "1.0", "status": "draft", "name": "Bulk order price",
        "type": "Calculation",
        "statement": "Tea costs 5 and everything else 3 per unit; orders of 10 or more get 1 off per unit.",
        "inputs": [{"name": "kind", "term": "product kind", "type": "str"},
                   {"name": "qty", "term": "quantity", "type": "int"}],
        "outputs": [{"name": "total", "term": "total price", "type": "int"}],
        "logic": {"kind": "decision", "hit_policy": "first", "define": {"unit": "5 if kind == 'tea' else 3"},
                  "rules": [{"when": bulk_test, "then": {"total": "unit * qty - qty"}},
                            {"otherwise": True, "then": {"total": "unit * qty"}}]},
        "depends_on": [],
        "source": {"path": "src/shop.py", "symbol": "price", "lines": {"start": 5, "end": 9}},
        "covers_candidates": SHOP_CANDS,
        "test_vectors": [{"inputs": {"kind": "tea", "qty": 9}, "purpose": "below bulk"},
                         {"inputs": {"kind": "tea", "qty": 10}, "purpose": "bulk boundary"},
                         {"inputs": {"kind": "cake", "qty": 11}, "purpose": "above bulk"}],
    }


def shop_answer(bulk_test="qty >= 10", **extra_card_fields):
    card = {**shop_card(bulk_test), **extra_card_fields}
    return {"path": "src/shop.py", "cards": [card],
            "dispositions": [{"candidate_id": c, "decision": "rule", "card_ref": "d1"} for c in SHOP_CANDS]}


UTIL_ANSWER = {"path": "src/util.py", "cards": [],
               "dispositions": [{"candidate_id": "src/util.py:show:2", "decision": "not_a_rule",
                                 "reason": "presentation: display formatting only"}]}


def bundle_of(user):
    return json.JSONDecoder().raw_decode(user)[0]  # the bundle; the output contract follows it


class Scripted(LLMClient):
    """Answers by (path, attempt) and records each answer as a replay fixture."""
    provider = "scripted"

    def __init__(self, answers):
        self.answers, self.calls, self.retries, self.bundles = answers, [], [], []

    def call_tool(self, system, user, tool_name, tool_schema, model, max_tokens, run_id=None):
        b = bundle_of(user)
        attempt = 1 if b["retry"] is None else b["retry"]["attempt"]
        self.calls.append((b["file"]["path"], attempt))
        self.bundles.append(b)
        if b["retry"]:
            self.retries.append(b["retry"])
        answer = copy.deepcopy(self.answers[(b["file"]["path"], attempt)])
        key = request_key(system, user, tool_name)
        save_fixture(key, tool_name, answer, "scripted")
        return answer, {"provider": "scripted", "model": "scripted", "key": key, "input_tokens": None,
                        "output_tokens": None, "latency_s": 0.0, "request": None}


GOOD = {("src/shop.py", 1): shop_answer("qty > 10"), ("src/shop.py", 2): shop_answer(),
        ("src/util.py", 1): UTIL_ANSWER}


@pytest.fixture
def ty(tmp_path, monkeypatch):
    src = tmp_path / "src_repo"
    (src / "src").mkdir(parents=True)
    (src / "src/shop.py").write_text(SHOP)
    (src / "src/util.py").write_text(UTIL)
    (src / "src/empty.py").write_text("")
    (src / "src/cli.py").write_text(CLI)
    adapter = tmp_path / "adapter_ty.py"
    adapter.write_text(textwrap.dedent(ADAPTER))
    cfg = {"key": "TY", "name": "Tiny shop", "url": "https://example.invalid/ty.git", "commit": COMMIT,
           "scope_paths": ["src"], "include": ["**/*.py"], "batch_size": 5, "adapter": str(adapter),
           "policy_docs": []}
    monkeypatch.setenv("LLM_FIXTURE_DIR", str(tmp_path / "fixtures"))
    monkeypatch.setenv("HANDOFF_DIR", str(tmp_path / "handoff"))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    harness.clear_cache()

    def fresh(name):
        monkeypatch.setenv("STORE_DIR", str(tmp_path / name / "store"))
        monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / name / "ws"))
        snapshot(cfg, from_folder=src)
        return cfg

    fresh("first")
    return cfg, fresh


def outcome(run_id):
    run = sm.get_run(run_id)
    cards = {c["id"]: c["status"] for c in sm.list_cards("TY")}
    return cards, {k: run["counts"][k] for k in ("candidates", "cards", "in_review", "evidence_failed",
                                                 "coverage_pct")}, run["status"]


def test_record_then_replay_gives_same_ids_statuses_and_full_coverage(ty):
    cfg, fresh = ty
    client = Scripted(GOOD)
    lines = []
    assert build_run.run("TY", 1, client=client, cfg=cfg, out=lines.append) == 0
    # empty.py has no candidates and cli.py only a settled __main__ guard: no agent call for either;
    # shop.py is retried once (boundary bug fixed)
    assert client.calls == [("src/shop.py", 1), ("src/shop.py", 2), ("src/util.py", 1)]
    util_bundle = client.bundles[2]
    assert [c["id"] for c in util_bundle["facts"]["candidates"]] == ["src/util.py:show:2"]
    assert util_bundle["settled"] == [{"candidate_id": "src/util.py:<module>:7", "decision": "not_a_rule",
                                       "reason": build_run.MAIN_GUARD_REASON}]
    retry = client.retries[0]
    assert retry["card_failures"][0]["failed_gates"] == ["E7"]
    assert 1 <= len(retry["card_failures"][0]["mismatches"]) <= 5
    assert retry["previous_submission"]["cards"][0]["logic"]["rules"][0]["when"] == "qty > 10"
    recorded = outcome("TY-run-001")
    assert recorded == ({"TY-R001": "in_review"},
                        {"candidates": 7, "cards": 1, "in_review": 1, "evidence_failed": 0,
                         "coverage_pct": 100.0},
                        "completed")
    card = sm.get_card("TY-R001")
    assert card["source"]["span_hash"].startswith("sha256:") and card["source"]["commit"] == COMMIT
    assert card["provenance"]["attempt"] == 2
    assert card["provenance"]["prompt_version"] == prompts.prompt_version()
    assert all(v["passed"] is True for v in card["test_vectors"])
    rdir = sm.run_dir("TY-run-001")
    assert sorted(p.name for p in (rdir / "llm").iterdir()) == ["001.json", "002.json", "003.json"]
    assert (rdir / "extraction/src/shop.py.attempt2.json").exists()
    disp = json.loads((rdir / "dispositions.json").read_text())
    assert disp["src/empty.py"] == []
    assert disp["src/cli.py"] == [{"candidate_id": "src/cli.py:<module>:3", "decision": "not_a_rule",
                                   "reason": build_run.MAIN_GUARD_REASON}]
    assert [d["candidate_id"] for d in disp["src/util.py"]] == ["src/util.py:<module>:7",
                                                                "src/util.py:show:2"]
    run = sm.get_run("TY-run-001")
    assert run["counts"]["settled"] == 2 and run["files"]["src/cli.py"]["agent"] is False
    assert "| `src/empty.py` | 0 |" in (sm.generated_dir("TY") / "coverage.md").read_text()
    assert any("coverage 100.0%" in line for line in lines) and "  lint: OK" in lines

    for name in ("replay1", "replay2"):  # fake replays in fresh Stores
        fresh(name)
        assert build_run.run("TY", 1, cfg=cfg, out=lambda s: None) == 0
        assert outcome("TY-run-001") == recorded


def test_failing_retry_saves_evidence_failed_and_strips_agent_system_fields(ty):
    cfg, _ = ty
    bad = shop_answer("qty > 10", id="TY-R999", binding_key="made-up")
    bad["cards"][0]["test_vectors"][0]["observed"] = {"total": 1}
    client = Scripted({("src/shop.py", 1): shop_answer("qty > 10"), ("src/shop.py", 2): bad,
                       ("src/util.py", 1): UTIL_ANSWER})
    assert build_run.run("TY", 1, client=client, cfg=cfg, out=lambda s: None) == 0
    run = sm.get_run("TY-run-001")
    assert run["status"] == "completed_with_failures" and run["counts"]["evidence_failed"] == 1
    card = sm.get_card("TY-R001")  # the agent's id and binding key are ignored
    assert card["status"] == "evidence_failed" and card["binding_key"] != "made-up"
    assert card["evidence"]["gates"]["E7"] is False
    warnings = run["files"]["src/shop.py"]["warnings"]
    assert any("'id'" in w for w in warnings) and any("observed" in w for w in warnings)


def test_bad_dispositions_make_the_run_incomplete(ty):
    cfg, _ = ty
    no_disp = {"path": "src/util.py", "cards": [], "dispositions": []}
    client = Scripted({("src/shop.py", 1): shop_answer(), ("src/util.py", 1): no_disp,
                       ("src/util.py", 2): no_disp})
    assert build_run.run("TY", 1, client=client, cfg=cfg, out=lambda s: None) == 1
    run = sm.get_run("TY-run-001")
    assert run["status"] == "incomplete" and run["counts"]["missing"] == ["src/util.py:show:2"]
    assert client.retries[0]["disposition_problems"] == ["src/util.py:show:2: no disposition"]


def write_response(folder, n, obj, fenced=False):
    text = json.dumps(obj)
    (folder / f"response-{n:03d}.json").write_text(f"```json\n{text}\n```\n" if fenced else text)


def test_handoff_pauses_and_resume_never_redoes_finished_files(ty, tmp_path, monkeypatch):
    cfg, _ = ty
    monkeypatch.setenv("LLM_PROVIDER", "handoff")
    folder = tmp_path / "handoff" / "TY-run-001"
    lines = []
    assert build_run.run("TY", 1, cfg=cfg, out=lines.append) == 0
    run = sm.get_run("TY-run-001")
    assert run["status"] == "waiting_for_handoff" and run["pending"]["path"] == "src/shop.py"
    req = (folder / "request-001.md").read_text()
    assert req.splitlines()[0] == INSTRUCTION.format(n="001")
    assert "# System" in req and "# User" in req and "# Tool input schema: submit_extraction" in req
    assert any("--resume TY-run-001" in line for line in lines)
    assert any("Files that still need the agent: 2 (src/shop.py, src/util.py)" in line for line in lines)

    def resume():
        return build_run.run(resume="TY-run-001", cfg=cfg, out=lines.append)

    assert resume() == 0 and not (folder / "request-002.md").exists()  # no answer yet: same request
    write_response(folder, 1, {"path": "src/shop.py", "cards": "nope"})
    assert resume() == 0
    assert "Your previous answer was rejected" in (folder / "request-002.md").read_text()
    write_response(folder, 2, shop_answer("qty > 10"), fenced=True)
    assert resume() == 0  # E7 fails: the retry is request 003
    assert '"card_failures"' in (folder / "request-003.md").read_text()
    write_response(folder, 3, shop_answer())
    assert resume() == 0  # shop.py done; util.py asks request 004
    assert sm.get_run("TY-run-001")["files"]["src/shop.py"]["in_review"] == 1
    write_response(folder, 4, UTIL_ANSWER)
    assert resume() == 0
    run = sm.get_run("TY-run-001")
    assert run["status"] == "completed" and run["counts"]["coverage_pct"] == 100.0
    # 4 requests were sent (001 was rejected by the schema); 3 answers were accepted
    assert run["counts"]["llm_requests"] == 4 and run["counts"]["llm_calls"] == 3
    assert jsonio.load(sm.run_dir("TY-run-001") / "llm/001.json")["rejected_requests"] == ["request-001.md"]
    assert [s["name"] for s in run["stages"]].count("snapshot") == 1  # resumes keep the first time
    assert [h["event"] for h in sm.get_card("TY-R001")["history"]] == ["drafted"]  # saved once
    assert len(list((tmp_path / "fixtures").glob("*.json"))) == 3  # accepted answers only
    assert jsonio.load(sm.run_dir("TY-run-001") / "llm/001.json")["model"] == "handoff"
    assert resume() == 0 and lines[-1] == "Run TY-run-001 is already completed; nothing to do."


def test_stability_run_writes_no_cards(ty):
    cfg, _ = ty
    client = Scripted({**GOOD, ("src/shop.py", 1): shop_answer()})
    assert build_run.run("TY", 1, mode="stability", client=client, cfg=cfg, out=lambda s: None) == 0
    assert sm.list_cards("TY") == []
    assert (sm.run_dir("TY-run-001") / "cards/src/shop.py/d1.json").exists()
    assert sm.get_run("TY-run-001")["status"] == "completed"


def test_agent_disposition_of_a_settled_candidate_is_ignored(ty):
    cfg, _ = ty
    util = copy.deepcopy(UTIL_ANSWER)
    util["dispositions"].append({"candidate_id": "src/util.py:<module>:7", "decision": "rule",
                                 "card_ref": "d9"})
    client = Scripted({("src/shop.py", 1): shop_answer(), ("src/util.py", 1): util})
    assert build_run.run("TY", 1, client=client, cfg=cfg, out=lambda s: None) == 0
    run = sm.get_run("TY-run-001")
    assert run["status"] == "completed" and run["counts"]["coverage_pct"] == 100.0
    assert len(client.calls) == 2  # no retry: the settled candidate isn't the agent's to dispose of
    assert any("settled candidate" in w for w in run["files"]["src/util.py"]["warnings"])


@pytest.mark.parametrize("code, settled", [
    ('if __name__ == "__main__":', True),
    ("if __name__ == '__main__':  # run", True),
    ("if '__main__' == __name__:", True),
    ('if __name__ == "__main__" and DEBUG:', False),
    ("if __name__ == \"__main__':", False),
    ('if name == "__main__":', False),
])
def test_settle_only_matches_a_plain_main_guard(code, settled):
    cand = {"id": "a.py:<module>:1", "symbol": "<module>", "line": 1, "kinds": ["condition"], "code": code}
    assert bool(build_run.settle({"candidates": [cand]})) is settled
    assert build_run.settle({"candidates": [{**cand, "symbol": "main"}]}) == []
