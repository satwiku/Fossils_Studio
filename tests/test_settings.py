from pathlib import Path

import pytest

from scripts import settings


def test_load_repos_has_gr():
    repos = settings.load_repos()
    assert [r["key"] for r in repos] == ["GR"]
    gr = repos[0]
    assert gr["commit"] == "d6407909c73b2ba61bfa7568af0d9bdce1902fd5"
    assert gr["adapter"] == "adapters/gilded_rose.py"


def test_load_users_has_three_roles():
    users = settings.load_users()
    assert sorted(u["role"] for u in users) == ["general", "runner", "sme"]


@pytest.mark.parametrize("raw,expected", [
    ("handoff             # handoff (local, no key) | anthropic", "handoff"),
    ("handoff", "handoff"),
    ("  store  ", "store"),
    ('"quoted value"', "quoted value"),
    ("a#b", "a#b"),  # a '#' with no whitespace before it is part of the value
    ("", ""),
])
def test_clean_value_strips_inline_comments(raw, expected):
    assert settings.clean_value(raw) == expected


def test_values_follow_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("STORE_DIR", str(tmp_path / "s"))
    monkeypatch.setenv("LLM_PROVIDER", "fake   # tests only")
    monkeypatch.setenv("RULES_HUB_MAX_TOKENS", "1234")
    assert settings.STORE_DIR == tmp_path / "s"
    assert settings.LLM_PROVIDER == "fake"
    assert settings.MAX_TOKENS == 1234


def test_relative_paths_resolve_against_repo_root(monkeypatch):
    monkeypatch.setenv("WORKSPACE_DIR", "workspace")
    assert settings.WORKSPACE_DIR == settings.REPO_ROOT / "workspace"


def test_handoff_dir_expands_home(monkeypatch):
    monkeypatch.setenv("HANDOFF_DIR", "~/fossils-handoff  # outside the repo")
    assert settings.HANDOFF_DIR == Path.home() / "fossils-handoff"


def test_empty_values_fall_back_to_defaults(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "")
    monkeypatch.setenv("STORE_DIR", "")
    assert settings.LLM_PROVIDER == "handoff"
    assert settings.STORE_DIR == settings.REPO_ROOT / "store"


def test_bad_provider_is_rejected(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    with pytest.raises(ValueError):
        _ = settings.LLM_PROVIDER


def test_summary_never_contains_the_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret-value")
    s = settings.summary()
    assert s["ANTHROPIC_API_KEY"] == "set"
    assert "sk-secret-value" not in repr(s)
