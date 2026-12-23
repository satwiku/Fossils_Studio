"""Project settings, read from `.env` and the environment, plus the YAML config files.

Values are read from the environment each time they are accessed (`settings.STORE_DIR`),
so a test can point `STORE_DIR` at a temporary folder with `monkeypatch.setenv`.
Variables already set in the environment win over `.env`.

Relative `STORE_DIR`, `WORKSPACE_DIR` and `HANDOFF_DIR` are resolved against the repo root;
`~` is expanded. Inline comments (`KEY=value   # comment`) are stripped.

The API key and the Studio sign-in secret are never printed or logged: use `api_key()` only where the
client is built, and `jwt_secret()` only where tokens are signed or checked (studio/api/auth.py).
"""
from __future__ import annotations

import argparse
import os
import re
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
CONFIG_DIR: Path = REPO_ROOT / "config"

load_dotenv(REPO_ROOT / ".env", override=False)

LLM_PROVIDERS = ("handoff", "anthropic", "fake")

_DEFAULTS: dict[str, str] = {
    "LLM_PROVIDER": "handoff",
    "HANDOFF_DIR": "~/fossils-handoff",
    "RULES_HUB_EXTRACT_MODEL": "claude-sonnet-5-5",
    "RULES_HUB_EXPLAIN_MODEL": "claude-sonnet-5-5",
    "RULES_HUB_MAX_TOKENS": "16000",
    "STORE_DIR": "store",
    "WORKSPACE_DIR": "workspace",
}

_INLINE_COMMENT = re.compile(r"\s+#.*$")


def clean_value(raw: str) -> str:
    """Strip an inline `# comment`, surrounding whitespace and matching quotes."""
    value = _INLINE_COMMENT.sub("", raw).strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return value


def env(name: str, default: str | None = None) -> str:
    """An environment value, cleaned; empty values fall back to the project default."""
    value = clean_value(os.environ.get(name, ""))
    if value:
        return value
    if default is not None:
        return default
    return _DEFAULTS.get(name, "")


def _path(name: str) -> Path:
    p = Path(env(name)).expanduser()
    return p if p.is_absolute() else (REPO_ROOT / p)


def _llm_provider() -> str:
    provider = env("LLM_PROVIDER").lower()
    if provider not in LLM_PROVIDERS:
        raise ValueError(f"LLM_PROVIDER must be one of {LLM_PROVIDERS}, got {provider!r}")
    return provider


def _max_tokens() -> int:
    raw = env("RULES_HUB_MAX_TOKENS")
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"RULES_HUB_MAX_TOKENS must be an integer, got {raw!r}") from None


_LAZY = {
    "STORE_DIR": lambda: _path("STORE_DIR"),
    "WORKSPACE_DIR": lambda: _path("WORKSPACE_DIR"),
    "HANDOFF_DIR": lambda: _path("HANDOFF_DIR"),
    "LLM_PROVIDER": _llm_provider,
    "EXTRACT_MODEL": lambda: env("RULES_HUB_EXTRACT_MODEL"),
    "EXPLAIN_MODEL": lambda: env("RULES_HUB_EXPLAIN_MODEL"),
    "MAX_TOKENS": _max_tokens,
}


def __getattr__(name: str) -> Any:  # PEP 562: settings.STORE_DIR etc. are read on access
    if name in _LAZY:
        return _LAZY[name]()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def api_key() -> str:
    """The Anthropic API key, or '' when not set. Never log the return value."""
    return env("ANTHROPIC_API_KEY", default="")


def jwt_secret() -> str:
    """The secret that signs Fossils Studio sign-in tokens (STUDIO_JWT_SECRET), or ''. Never log it."""
    return env("STUDIO_JWT_SECRET", default="")


def _load_yaml_list(filename: str, key: str) -> list[dict[str, Any]]:
    path = CONFIG_DIR / filename
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    items = data.get(key)
    if not isinstance(items, list):
        raise ValueError(f"{path}: expected a list under {key!r}")
    return items


def load_repos() -> list[dict[str, Any]]:
    """The repositories in config/repos.yaml, in file order."""
    return _load_yaml_list("repos.yaml", "repos")


def load_users() -> list[dict[str, Any]]:
    """The mock users in config/users.yaml, in file order."""
    return _load_yaml_list("users.yaml", "users")


def summary() -> dict[str, Any]:
    """Current settings for display. The API key is shown only as set / not set."""
    out: dict[str, Any] = {name: str(fn()) for name, fn in _LAZY.items()}
    out["REPO_ROOT"] = str(REPO_ROOT)
    out["ANTHROPIC_API_KEY"] = "set" if api_key() else "not set"
    out["STUDIO_JWT_SECRET"] = "set" if jwt_secret() else "not set"
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show the current Rules Hub settings (secrets hidden).")
    parser.add_argument("--repos", action="store_true", help="also list the configured repo keys")
    args = parser.parse_args(argv)
    for name, value in sorted(summary().items()):
        print(f"{name}={value}")
    if args.repos:
        print("repos=" + ",".join(r["key"] for r in load_repos()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
