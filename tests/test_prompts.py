"""Prompt building, and the guarantee that nothing from the answer key reaches a GR prompt."""
import json
import re
from pathlib import Path

import pytest
import yaml

from scripts import prompts, schema_tools
from scripts.extract_code_facts import facts_for_file, numbered_source
from scripts.harness import load_adapter_meta
from scripts.snapshot_repo import repo_config, snapshot_dir

ROOT = Path(__file__).resolve().parents[1]
CFG = repo_config("GR")
SNAP = snapshot_dir("GR", CFG["commit"])
BATCH1 = ["python/gilded_rose.py", "python/tests/__init__.py", "python/tests/conftest.py",
          "python/tests/test_gilded_rose.py", "python/tests/test_gilded_rose_approvals.py"]


def test_system_prompt_order_and_version():
    system = prompts.extractor_system()
    assert system.startswith("# Extractor agent")
    heads = re.findall(r"^## SKILL: (\S+)$", system, re.M)
    assert heads == ["skills/rule-discovery.md", "skills/rule-card-schema.md", "skills/rule-notation.md",
                     "skills/evidence-grounding.md", "skills/sme-feedback-loop.md"]
    assert system.index(heads[-1]) < system.index("## GOLDEN EXAMPLES")
    assert "skills/examples/example-calculation.json" in system
    assert "\n---\n" not in system.split("## SKILL:")[1][:200]  # frontmatter stripped
    assert re.fullmatch(r"pv-[0-9a-f]{12}", prompts.prompt_version())


def test_user_prompt_is_the_bundle_then_the_contract_then_the_final_line():
    b = prompts.bundle("XX", "0" * 40, "src/a.py", "python", "   1| x = 1\n", {"candidates": []},
                       {"INPUTS": {}, "OUTPUTS": {}, "DOMAIN": {}}, [], [], None)
    user = prompts.extractor_user(b)
    assert user.endswith("\nCall submit_extraction exactly once.\n")
    assert sorted(b) == ["commit", "facts", "feedback", "file", "frozen", "repo_key", "retry", "settled",
                         "vocabulary"]
    parsed, end = json.JSONDecoder().raw_decode(user)
    assert parsed == b
    contract = user[end:]
    # D38: a skeleton of the required top-level keys, with this file's path
    skeleton = '{"path": "src/a.py", "cards": [...], "dispositions": [...]}'
    assert skeleton in contract.splitlines()
    required = json.loads(skeleton.replace("[...]", "[]"))
    assert sorted(required) == sorted(schema_tools.extraction_tool_schema()["required"])
    assert "Don't open, read or search any other file or folder." in contract


def test_prompt_version_covers_the_output_contract(monkeypatch):
    before = prompts.prompt_version()
    prompts.prompt_version.cache_clear()
    monkeypatch.setattr(prompts, "OUTPUT_CONTRACT", prompts.OUTPUT_CONTRACT + " ")
    try:
        assert prompts.prompt_version() != before
    finally:
        prompts.prompt_version.cache_clear()


def gr_prompts():
    meta = load_adapter_meta(ROOT / CFG["adapter"])
    texts = [prompts.extractor_system()]
    for path in BATCH1:
        facts = facts_for_file(SNAP, path)
        base = dict(repo_key="GR", commit=CFG["commit"], path=path, language="python",
                    numbered_source=numbered_source(SNAP, path), facts=facts, meta=meta, frozen=[],
                    feedback=[])
        texts.append(prompts.extractor_user(prompts.bundle(**base)))
        retry = {"attempt": 2, "previous_submission": {"path": path, "cards": [], "dispositions": []},
                 "card_failures": [{"draft_ref": "d1", "failed_gates": ["E7"], "mismatches": []}]}
        texts.append(prompts.extractor_user(prompts.bundle(**base, retry=retry)))
    return texts


@pytest.mark.skipif(not SNAP.is_dir(), reason="no GR snapshot: python -m scripts.snapshot_repo --repo GR")
def test_no_answer_key_text_in_any_gr_prompt():
    key = yaml.safe_load((ROOT / CFG["answer_key"]).read_text(encoding="utf-8"))
    names = [r["name"] for r in key["rules"]]
    keys = [r["key"] for r in key["rules"]]
    anchors = [r["anchor_lines"] for r in key["rules"]]
    assert len(names) == 8 and all(len(a) >= 2 for a in anchors)
    for text in gr_prompts():
        low = text.lower()
        squashed = re.sub(r"\s+", "", text)
        for name in names:
            assert name.lower() not in low, name
        for k in keys:
            assert k not in text, k
        assert "GR-K" not in text and "answer-key" not in low and "answer_key" not in low
        for a in anchors:
            for form in (", ".join(map(str, a)), ",".join(map(str, a))):
                assert f"[{form}]" not in text, a
            assert "[" + ",".join(map(str, a)) + "]" not in squashed, a
