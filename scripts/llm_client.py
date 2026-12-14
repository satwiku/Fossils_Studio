"""The only way to reach an LLM. `LLM_PROVIDER` picks the client:

- `handoff` (default, local, no API key): each request is written to
  `<HANDOFF_DIR>/<run_id>/request-<NNN>.md` and answered in a separate Claude Code window, which
  writes `response-<NNN>.json` next to it. The caller gets `HandoffPending(path)` until the answer
  exists; then the answer is validated against the tool schema (an invalid answer gives a new
  request that lists the errors), saved as a replay fixture, and returned.
- `anthropic`: the Anthropic Python SDK (needs `ANTHROPIC_API_KEY` or an `ant auth login` profile).
- `fake` (tests): replays `tests/fixtures/llm/<key>.json`; with `LLM_RECORD=1` it calls Anthropic
  and records the fixture.

key = sha256(system + user + tool_name)[:16]. `call_tool` returns `(tool_input, usage)`, where
usage = {provider, model, key, input_tokens, output_tokens, latency_s, request, requests}; `requests`
counts every request sent for this answer (handoff: rejected requests too; anthropic/fake: 1). Nothing here
writes to `store/`; `build_run` logs each call through `store_manager`. The API key is never logged.

    python -m scripts.llm_client --key system.txt user.txt submit_extraction
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from scripts import jsonio, settings
from scripts.schema_tools import validate

INSTRUCTION = ("Follow the instructions below exactly. Write ONLY a JSON object that matches the schema "
               "at the end to `response-{n}.json` in this folder. Don't open any other file.")
MAX_ERRORS_SHOWN = 30
_FENCE = re.compile(r"^\s*```[a-zA-Z]*\s*\n(.*)\n\s*```\s*$", re.S)
# Models that reject `temperature` and a forced `tool_choice` (DECISIONS D33).
_NO_SAMPLING = re.compile(r"^claude-(?:(?:opus|sonnet|haiku)-(?:[5-9]|4-[7-9])|fable|mythos)")


class LLMError(Exception):
    """The provider failed or answered without a usable tool call."""


class HandoffPending(Exception):
    """A handoff request is waiting for its answer at `path`."""

    def __init__(self, path: Path, n: int, reason: str = "waiting") -> None:
        super().__init__(f"handoff request waiting for an answer: {path}")
        self.path = Path(path)
        self.n = n
        self.reason = reason


def request_key(system: str, user: str, tool_name: str) -> str:
    return hashlib.sha256((system + user + tool_name).encode("utf-8")).hexdigest()[:16]


def fixture_dir() -> Path:
    raw = settings.env("LLM_FIXTURE_DIR", default="")
    return Path(raw).expanduser() if raw else settings.REPO_ROOT / "tests" / "fixtures" / "llm"


def save_fixture(key: str, tool_name: str, tool_input: Mapping[str, Any], model: str) -> Path:
    return jsonio.dump({"key": key, "tool_name": tool_name, "model": model, "tool_input": dict(tool_input)},
                       fixture_dir() / f"{key}.json")


def parse_json_text(text: str) -> Any:
    """JSON from a response file; a single surrounding ``` fence is tolerated."""
    m = _FENCE.match(text)
    return json.loads(m.group(1) if m else text)


def _usage(provider: str, model: str, key: str, started: float, input_tokens: int | None = None,
           output_tokens: int | None = None, request: str | None = None) -> dict[str, Any]:
    return {"provider": provider, "model": model, "key": key, "input_tokens": input_tokens,
            "output_tokens": output_tokens, "latency_s": round(time.monotonic() - started, 3),
            "request": request, "requests": 1}


class LLMClient:
    provider = "base"

    def call_tool(self, system: str, user: str, tool_name: str, tool_schema: dict[str, Any], model: str,
                  max_tokens: int, run_id: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        raise NotImplementedError


# ── anthropic ──────────────────────────────────────────────────────────────────────────


class AnthropicClient(LLMClient):
    """One tool call per request. The SDK retries rate-limit (429) and overloaded (529) errors
    twice with backoff (`max_retries=2`)."""

    provider = "anthropic"

    def __init__(self) -> None:
        self._client: Any = None

    def _sdk(self) -> Any:
        if self._client is None:
            import anthropic  # imported lazily: handoff and fake modes never need it

            key = settings.api_key()
            self._client = anthropic.Anthropic(api_key=key or None, max_retries=2)
        return self._client

    @staticmethod
    def request_args(system: str, user: str, tool_name: str, tool_schema: dict[str, Any], model: str,
                     max_tokens: int) -> dict[str, Any]:
        args: dict[str, Any] = {
            "model": model, "max_tokens": max_tokens, "system": system,
            "messages": [{"role": "user", "content": user}],
            "tools": [{"name": tool_name, "description": f"Submit the result. Call {tool_name} exactly once.",
                       "input_schema": tool_schema}],
        }
        if _NO_SAMPLING.match(model):
            args["tool_choice"] = {"type": "auto"}  # forced tool_choice and temperature are rejected
        else:
            args["tool_choice"] = {"type": "tool", "name": tool_name}
            args["temperature"] = 0
        return args

    def call_tool(self, system: str, user: str, tool_name: str, tool_schema: dict[str, Any], model: str,
                  max_tokens: int, run_id: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        import anthropic

        key = request_key(system, user, tool_name)
        started = time.monotonic()
        try:
            msg = self._sdk().messages.create(**self.request_args(system, user, tool_name, tool_schema,
                                                                    model, max_tokens))
        except anthropic.APIStatusError as e:
            raise LLMError(f"Anthropic API error {e.status_code}: {e.message}") from None
        except anthropic.APIConnectionError as e:
            raise LLMError(f"cannot reach the Anthropic API: {e}") from None
        if msg.stop_reason == "refusal":
            raise LLMError("the model declined the request (stop_reason refusal)")
        if msg.stop_reason == "max_tokens":
            raise LLMError(f"the answer was cut off at max_tokens={max_tokens}; raise RULES_HUB_MAX_TOKENS")
        calls = [b for b in msg.content if b.type == "tool_use" and b.name == tool_name]
        if len(calls) != 1:
            raise LLMError(f"expected exactly one {tool_name} call, got {len(calls)}")
        usage = _usage(self.provider, msg.model, key, started, msg.usage.input_tokens,
                       msg.usage.output_tokens)
        return dict(calls[0].input), usage


# ── fake (tests) ───────────────────────────────────────────────────────────────────────


class FakeClient(LLMClient):
    provider = "fake"

    def call_tool(self, system: str, user: str, tool_name: str, tool_schema: dict[str, Any], model: str,
                  max_tokens: int, run_id: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        key = request_key(system, user, tool_name)
        started = time.monotonic()
        path = fixture_dir() / f"{key}.json"
        if not path.exists():
            if settings.env("LLM_RECORD", default="") == "1":
                tool_input, usage = AnthropicClient().call_tool(system, user, tool_name, tool_schema, model,
                                                                max_tokens, run_id)
                save_fixture(key, tool_name, tool_input, usage["model"])
                return tool_input, {**usage, "provider": "fake(recorded)"}
            raise LLMError(f"no LLM fixture {path} for this prompt (key {key}). Record it with "
                           "LLM_RECORD=1 and an API key, or answer it once with LLM_PROVIDER=handoff.")
        fx = jsonio.load(path)
        if fx.get("tool_name") != tool_name:
            raise LLMError(f"{path}: recorded for tool {fx.get('tool_name')!r}, not {tool_name!r}")
        errs = validate(tool_schema, fx["tool_input"])
        if errs:
            raise LLMError(f"{path}: fixture does not match the tool schema: {errs[:3]}")
        return fx["tool_input"], _usage(self.provider, fx.get("model", "fake"), key, started)


# ── handoff (local) ────────────────────────────────────────────────────────────────────


def handoff_root() -> Path:
    root = Path(settings.HANDOFF_DIR).resolve()
    if root.is_relative_to(settings.REPO_ROOT.resolve()):
        raise LLMError(f"HANDOFF_DIR {root} is inside the repository; set it to a folder outside it "
                       "(e.g. ~/fossils-handoff)")
    return root


def render_request(n: int, system: str, user: str, tool_name: str, tool_schema: dict[str, Any],
                   errors: list[str] | None = None) -> str:
    num = f"{n:03d}"
    parts = [INSTRUCTION.format(n=num), "",
             f"<!-- handoff request {num}; tool {tool_name} -->", "",
             "# System", "", system.rstrip("\n"), "",
             "# User", "", user.rstrip("\n"), ""]
    if errors:
        shown = errors[:MAX_ERRORS_SHOWN]
        more = len(errors) - len(shown)
        parts += ["# Your previous answer was rejected", "",
                  "It did not match the schema. Fix these errors and write the complete JSON object "
                  "again:", ""]
        parts += [f"- {e}" for e in shown] + ([f"- … and {more} more"] if more > 0 else []) + [""]
    parts += [f"# Tool input schema: {tool_name}", "",
              f"Write ONLY one JSON object matching this schema to `response-{num}.json`.", "",
              "```json", json.dumps(tool_schema, indent=2, sort_keys=True), "```", ""]
    return "\n".join(parts)


class HandoffClient(LLMClient):
    """Index file `<HANDOFF_DIR>/<run_id>/handoff.json` maps each request number to its key."""

    provider = "handoff"

    def call_tool(self, system: str, user: str, tool_name: str, tool_schema: dict[str, Any], model: str,
                  max_tokens: int, run_id: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        if not run_id:
            raise LLMError("handoff needs a run_id (requests are grouped per run)")
        key = request_key(system, user, tool_name)
        started = time.monotonic()
        folder = handoff_root() / run_id
        index_path = folder / "handoff.json"
        index = jsonio.load(index_path) if index_path.exists() else {"run_id": run_id, "requests": []}
        mine = [r for r in index["requests"] if r["key"] == key]

        def new_request(errors: list[str] | None) -> HandoffPending:
            n = len(index["requests"]) + 1
            path = folder / f"request-{n:03d}.md"
            jsonio.write_text_atomic(render_request(n, system, user, tool_name, tool_schema, errors), path)
            index["requests"].append({"n": n, "key": key, "tool_name": tool_name, "request": path.name,
                                      "response": f"response-{n:03d}.json", "state": "pending",
                                      "errors": []})
            jsonio.dump(index, index_path)
            return HandoffPending(path, n, "rejected" if errors else "new")

        if not mine:
            raise new_request(None)
        entry = mine[-1]
        response = folder / entry["response"]
        if not response.exists():
            raise HandoffPending(folder / entry["request"], entry["n"], "waiting")
        try:
            tool_input = parse_json_text(response.read_text(encoding="utf-8"))
            errors = validate(tool_schema, tool_input)
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            tool_input, errors = None, [f"<root>: not valid JSON ({e})"]
        if errors:
            entry["state"], entry["errors"] = "rejected", errors
            raise new_request(errors)
        if entry["state"] != "accepted":
            entry["state"] = "accepted"
            jsonio.dump(index, index_path)
        label = settings.env("HANDOFF_MODEL_LABEL", default="handoff")
        save_fixture(key, tool_name, tool_input, label)
        usage = _usage(self.provider, label, key, started, request=entry["request"])
        usage["requests"] = len(mine)  # every request written for this prompt, rejected ones included
        usage["rejected_requests"] = [r["request"] for r in mine if r["state"] == "rejected"]
        return tool_input, usage


def get_client(provider: str | None = None) -> LLMClient:
    provider = provider or settings.LLM_PROVIDER
    clients = {"handoff": HandoffClient, "anthropic": AnthropicClient, "fake": FakeClient}
    if provider not in clients:
        raise LLMError(f"unknown LLM provider {provider!r}")
    return clients[provider]()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.llm_client",
                                     description="LLM access (handoff | anthropic | fake). Shows the request "
                                                 "key of a prompt; calls are made by build_run.")
    parser.add_argument("--key", nargs=3, metavar=("SYSTEM_FILE", "USER_FILE", "TOOL_NAME"),
                        help="print the fixture key for a system/user prompt pair")
    args = parser.parse_args(argv)
    if args.key:
        s, u, t = args.key
        print(request_key(Path(s).read_text(encoding="utf-8"), Path(u).read_text(encoding="utf-8"), t))
        return 0
    print(f"provider={settings.LLM_PROVIDER} fixtures={fixture_dir()} "
          f"handoff_dir={settings.HANDOFF_DIR} model={settings.EXTRACT_MODEL}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
