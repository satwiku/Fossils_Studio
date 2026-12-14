import json

import pytest

from scripts import llm_client as lc
from scripts import settings

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["answer"],
          "properties": {"answer": {"type": "integer"}}}


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_FIXTURE_DIR", str(tmp_path / "fx"))
    monkeypatch.setenv("HANDOFF_DIR", str(tmp_path / "handoff"))
    monkeypatch.delenv("LLM_RECORD", raising=False)
    monkeypatch.delenv("HANDOFF_MODEL_LABEL", raising=False)
    return tmp_path


def test_key_is_stable_and_depends_on_every_part():
    k = lc.request_key("s", "u", "t")
    assert k == lc.request_key("s", "u", "t") and len(k) == 16
    assert len({k, lc.request_key("s2", "u", "t"), lc.request_key("s", "u2", "t"),
                lc.request_key("s", "u", "t2")}) == 4


def test_fake_replays_fixtures_and_explains_a_missing_one(dirs):
    fake = lc.FakeClient()
    with pytest.raises(lc.LLMError, match="no LLM fixture"):
        fake.call_tool("s", "u", "tool", SCHEMA, "m", 100)
    lc.save_fixture(lc.request_key("s", "u", "tool"), "tool", {"answer": 42}, "handoff")
    out, usage = fake.call_tool("s", "u", "tool", SCHEMA, "m", 100)
    assert out == {"answer": 42} and usage["model"] == "handoff" and usage["input_tokens"] is None
    lc.save_fixture(lc.request_key("s", "u", "tool"), "tool", {"answer": "x"}, "handoff")
    with pytest.raises(lc.LLMError, match="does not match the tool schema"):
        fake.call_tool("s", "u", "tool", SCHEMA, "m", 100)


def test_handoff_request_response_cycle(dirs, monkeypatch):
    client = lc.HandoffClient()
    folder = dirs / "handoff" / "XX-run-001"
    with pytest.raises(lc.HandoffPending) as e:
        client.call_tool("SYSTEM TEXT", "USER TEXT", "tool", SCHEMA, "m", 100, run_id="XX-run-001")
    assert e.value.path == folder / "request-001.md" and e.value.reason == "new"
    text = e.value.path.read_text()
    assert text.splitlines()[0] == lc.INSTRUCTION.format(n="001")
    assert text.index("SYSTEM TEXT") < text.index("USER TEXT") < text.index('"answer"')

    with pytest.raises(lc.HandoffPending) as e:  # still unanswered
        client.call_tool("SYSTEM TEXT", "USER TEXT", "tool", SCHEMA, "m", 100, run_id="XX-run-001")
    assert e.value.reason == "waiting" and e.value.n == 1

    (folder / "response-001.json").write_text('{"answer": "forty-two"}')
    with pytest.raises(lc.HandoffPending) as e:  # invalid: a new request carrying the errors
        client.call_tool("SYSTEM TEXT", "USER TEXT", "tool", SCHEMA, "m", 100, run_id="XX-run-001")
    assert e.value.n == 2 and e.value.reason == "rejected"
    assert "answer: 'forty-two' is not of type 'integer'" in e.value.path.read_text()

    (folder / "response-002.json").write_text('```json\n{"answer": 42}\n```\n')
    monkeypatch.setenv("HANDOFF_MODEL_LABEL", "claude-code-window")
    out, usage = client.call_tool("SYSTEM TEXT", "USER TEXT", "tool", SCHEMA, "m", 100, run_id="XX-run-001")
    assert out == {"answer": 42}
    assert usage["model"] == "claude-code-window" and usage["output_tokens"] is None
    fx = json.loads((dirs / "fx" / f"{lc.request_key('SYSTEM TEXT', 'USER TEXT', 'tool')}.json").read_text())
    assert fx["tool_input"] == {"answer": 42}
    index = json.loads((folder / "handoff.json").read_text())
    assert [r["state"] for r in index["requests"]] == ["rejected", "accepted"]


def test_handoff_dir_must_be_outside_the_repo(monkeypatch):
    monkeypatch.setenv("HANDOFF_DIR", str(settings.REPO_ROOT / "handoff"))
    with pytest.raises(lc.LLMError, match="inside the repository"):
        lc.HandoffClient().call_tool("s", "u", "t", SCHEMA, "m", 1, run_id="XX-run-001")


def test_anthropic_request_args_follow_model_rules():
    new = lc.AnthropicClient.request_args("s", "u", "tool", SCHEMA, "claude-sonnet-5-5", 16000)
    assert new["tool_choice"] == {"type": "auto"} and "temperature" not in new
    assert new["tools"][0]["input_schema"] == SCHEMA and new["messages"] == [{"role": "user", "content": "u"}]
    old = lc.AnthropicClient.request_args("s", "u", "tool", SCHEMA, "claude-haiku-4-5", 16000)
    assert old["tool_choice"] == {"type": "tool", "name": "tool"} and old["temperature"] == 0


def test_get_client_by_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    assert isinstance(lc.get_client(), lc.FakeClient)
    assert isinstance(lc.get_client("handoff"), lc.HandoffClient)
    with pytest.raises(lc.LLMError):
        lc.get_client("other")
