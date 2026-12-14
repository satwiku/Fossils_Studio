import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from scripts import schema_tools

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = sorted((ROOT / "skills" / "examples").glob("*.json"))


def _refs(node):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "$ref":
                yield v
            else:
                yield from _refs(v)
    elif isinstance(node, list):
        for v in node:
            yield from _refs(v)


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.name)
def test_golden_examples_validate(path):
    assert schema_tools.validate_card(json.loads(path.read_text())) == []


def test_there_are_three_golden_examples():
    assert [p.name for p in EXAMPLES] == [
        "example-calculation.json", "example-decision.json", "example-invariant.json"]


def test_validate_card_gives_readable_errors():
    card = json.loads((ROOT / "skills/examples/example-decision.json").read_text())
    card["type"] = "Nonsense"
    card["logic"]["rules"][0]["then"] = {}
    card["test_vectors"] = card["test_vectors"][:2]
    errs = schema_tools.validate_card(card)
    assert any(e.startswith("type: ") for e in errs)
    assert any(e.startswith("logic.rules[0].then: ") for e in errs)
    assert any(e.startswith("test_vectors: ") for e in errs)
    assert schema_tools.validate_card(card) == errs  # deterministic order


def test_extraction_tool_schema_has_no_external_ref():
    tool = schema_tools.extraction_tool_schema()
    refs = list(_refs(tool))
    assert refs, "the inlined card schema still uses its internal $defs"
    assert all(r.startswith("#/$defs/") for r in refs)
    assert set(r.split("/")[-1] for r in refs) <= set(tool["$defs"])
    assert "$id" not in tool
    Draft202012Validator.check_schema(tool)


def test_tool_schema_accepts_an_agent_extraction_and_rejects_bad_dispositions():
    decision = json.loads((ROOT / "skills/examples/example-decision.json").read_text())
    invariant = json.loads((ROOT / "skills/examples/example-invariant.json").read_text())
    good = {"path": "src/x.py", "cards": [decision, invariant], "dispositions": [
        {"candidate_id": "src/x.py:f:3", "decision": "rule", "card_ref": "d3"},
        {"candidate_id": "src/x.py:f:4", "decision": "not_a_rule", "reason": "plumbing"},
        {"candidate_id": "src/x.py:f:5", "decision": "covered_by_frozen", "frozen_id": "ABC-R001"}]}
    assert schema_tools.validate_extraction(good) == []

    bad = json.loads(json.dumps(good))
    del bad["dispositions"][0]["card_ref"]
    del bad["dispositions"][1]["reason"]
    bad["cards"][0]["type"] = "Nonsense"
    errs = schema_tools.validate_extraction(bad)
    assert any(e.startswith("dispositions[0]") and "card_ref" in e for e in errs)
    assert any(e.startswith("dispositions[1]") and "reason" in e for e in errs)
    assert any(e.startswith("cards[0].type") for e in errs)


def test_review_tags_come_from_the_schema():
    tags = schema_tools.review_tags()
    assert "wrong_logic" in tags and "missed_rule" in tags and len(tags) == 11
