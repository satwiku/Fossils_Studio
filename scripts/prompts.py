"""Prompts for the extractor agent, built only from `agents/`, `skills/` and the per-file bundle.

Nothing from `answer-keys/` is read here (CLAUDE.md rule 5); `tests/test_prompts.py` checks it.

- `prompt_version()` = "pv-" + sha256(agent file, each skill in frontmatter order, both schemas,
  the golden examples in sorted order)[:12]
- `extractor_system()` = agent body, then `## SKILL: skills/<file>` per skill (body without
  frontmatter), then the golden examples as JSON
- `extractor_user(bundle)` = the bundle as stable JSON, then the output contract (a skeleton of
  the required top-level keys, and: open no file but the request), then
  "Call submit_extraction exactly once."

    python -m scripts.prompts --version
    python -m scripts.prompts --system
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from scripts import jsonio, settings

AGENT_PATH = settings.REPO_ROOT / "agents" / "extractor-agent.md"
SCHEMA_PATHS = (settings.REPO_ROOT / "skills" / "schemas" / "rule-card.schema.json",
                settings.REPO_ROOT / "skills" / "schemas" / "extraction-output.schema.json")
EXAMPLES_DIR = settings.REPO_ROOT / "skills" / "examples"
TOOL_NAME = "submit_extraction"
FINAL_LINE = f"Call {TOOL_NAME} exactly once."
# DECISIONS D38. Part of prompt_version.
OUTPUT_CONTRACT = """\
## Your answer
Answer with ONE {tool} call. Its input is a JSON object with exactly these top-level keys:
{skeleton}
- "path": exactly file.path above.
- "cards": the Rule Cards for this file ([] when there are none).
- "dispositions": one entry for every candidate in facts.candidates. Candidates listed in "settled" \
are already disposed of by the scripts: give them no disposition.
- optional "open_questions": a list of strings.
Use only what is in this request. Don't open, read or search any other file or folder."""


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """(frontmatter, body) of a markdown file that starts with a `---` YAML block."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end < 0:
        raise ValueError("frontmatter is not closed with ---")
    return yaml.safe_load(text[4:end]) or {}, text[end + 5:].lstrip("\n")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def skill_paths() -> list[Path]:
    """The extractor's skills, in the order its frontmatter lists them."""
    meta, _ = split_frontmatter(_read(AGENT_PATH))
    paths = [(AGENT_PATH.parent / s).resolve() for s in meta.get("skills", [])]
    for p in paths:
        if not p.is_relative_to(settings.REPO_ROOT / "skills") or not p.exists():
            raise ValueError(f"{AGENT_PATH.name}: skill {p} must be an existing file under skills/")
    return paths


def example_paths() -> list[Path]:
    return sorted(EXAMPLES_DIR.glob("*.json"))


def _rel(p: Path) -> str:
    return p.relative_to(settings.REPO_ROOT).as_posix()


@lru_cache(maxsize=1)
def prompt_version() -> str:
    h = hashlib.sha256()
    for p in [AGENT_PATH, *skill_paths(), *SCHEMA_PATHS, *example_paths()]:
        h.update(_rel(p).encode() + b"\0" + p.read_bytes() + b"\0")
    h.update(b"output-contract\0" + OUTPUT_CONTRACT.encode() + b"\0")
    return "pv-" + h.hexdigest()[:12]


@lru_cache(maxsize=1)
def extractor_system() -> str:
    _, body = split_frontmatter(_read(AGENT_PATH))
    parts = [body.rstrip("\n")]
    for p in skill_paths():
        _, skill_body = split_frontmatter(_read(p))
        parts += ["", f"## SKILL: {_rel(p)}", "", skill_body.rstrip("\n")]
    parts += ["", "## GOLDEN EXAMPLES (other domains; system fields shown as a finished card has them)", ""]
    for p in example_paths():
        parts += [f"### {_rel(p)}", "", "```json",
                  json.dumps(jsonio.load(p), indent=2, sort_keys=True, ensure_ascii=False), "```", ""]
    return "\n".join(parts).rstrip("\n") + "\n"


def bundle(repo_key: str, commit: str, path: str, language: str, numbered_source: str,
           facts: dict[str, Any], meta: dict[str, Any], frozen: list[dict[str, Any]],
           feedback: list[dict[str, Any]], retry: dict[str, Any] | None = None,
           settled: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The extractor's input for one file (BUILD_PLAN M4). `facts` holds only the candidates the
    agent must dispose of; `settled` lists those the scripts already disposed of (DECISIONS D39)."""
    return {
        "repo_key": repo_key,
        "commit": commit,
        "file": {"path": path, "language": language, "numbered_source": numbered_source},
        "facts": facts,
        "vocabulary": {"inputs": meta["INPUTS"], "outputs": meta["OUTPUTS"], "domain": meta["DOMAIN"]},
        "frozen": frozen,
        "feedback": feedback,
        "retry": retry,
        "settled": list(settled or []),
    }


def output_skeleton(path: str) -> str:
    return json.dumps({"path": path, "cards": ["..."], "dispositions": ["..."]}).replace('["..."]', "[...]")


def extractor_user(bundle: dict[str, Any]) -> str:
    contract = OUTPUT_CONTRACT.format(tool=TOOL_NAME, skeleton=output_skeleton(bundle["file"]["path"]))
    return jsonio.dumps(bundle) + "\n" + contract + "\n\n" + FINAL_LINE + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.prompts",
                                     description="Show the extractor's prompt version or system prompt.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--version", action="store_true")
    group.add_argument("--system", action="store_true")
    args = parser.parse_args(argv)
    print(prompt_version() if args.version else extractor_system(), end="\n" if args.version else "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
