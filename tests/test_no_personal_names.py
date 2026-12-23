"""No team member's personal name in the repo (CLAUDE.md rule 11, DECISIONS D69).

People are referred to by the role labels in `docs/disbursement/PLAN.md` ("Roles"). The names are stored
here only as SHA-256 hashes, so this file names no one. Hashes keep the names out of the text; they are not
a secret (short names can be guessed from them).

Scope: every file git would commit (tracked files plus untracked files that aren't ignored), except
`workspace/`, `studio/web/node_modules/` and `studio/web/dist/`. A `.docx` is read as text (its XML parts,
tags stripped); other binary files are skipped.
"""
from __future__ import annotations

import hashlib
import html
import re
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED = ("workspace/", "studio/web/node_modules/", "studio/web/dist/")

# SHA-256 of each personal name (a capitalised whole word), and of byline initials written after "@".
NAME_HASHES: frozenset[str] = frozenset({
    "52c4c176ade202c03ad6a09ec824ace0a0000455a204d1b70fc9564a6eb2c857",
    "76e11af94d353c6edf577441a23d0f5ebe7b3beb5fc36afd05987c3c14b46830",
    "b32e7ed8ad4c22f2db660769fdd2f97f8622c9dc12b756bb16d56f3fea28ce0f",
    "c397239daa919ff2cfac8c8f44820fd8c92463f495e9ed2cbef80c1a2456afc0",
    "dc46536c59c0340a9b12e18522806c4786b8c8e9e055dc2e1c00547b260a8fde",
    "eff3e578cae8385ebc3ba413ca17d0c9268b45a9f66a842dcd1439a8adbaf026",
})
INITIALS_HASHES: frozenset[str] = frozenset({
    "667e1c97e3c6f471580a5caf2852f9f4f4f064e77a00d41f3802bdae5238690d",
})
WORD = re.compile(r"\b[A-Z][a-z]+\b")  # a capitalised whole word; a possessive's "'s" is not part of it
BYLINE = re.compile(r"@\s?([A-Z]{2,3})\b")  # "@AB" or "@ AB"


def _sha(word: str) -> str:
    return hashlib.sha256(word.encode("utf-8")).hexdigest()


def find_names(text: str, names: frozenset[str] = NAME_HASHES,
               initials: frozenset[str] = INITIALS_HASHES) -> list[int]:
    """The line numbers (from 1) on which a word's or a byline's hash is one of the stored hashes."""
    return [n for n, line in enumerate(text.splitlines(), 1)
            if any(_sha(w) in names for w in WORD.findall(line))
            or any(_sha(i) in initials for i in BYLINE.findall(line))]


def scope_files() -> list[Path]:
    """Every file git would commit, minus the excluded folders."""
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                         cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    paths = sorted({p for p in out.split("\0") if p and not p.startswith(EXCLUDED)})
    return [ROOT / p for p in paths if (ROOT / p).is_file()]


def file_text(path: Path) -> str | None:
    """A file's text: a .docx's XML parts with the tags stripped (one line per paragraph); None for other
    binary files."""
    if path.suffix == ".docx":
        with zipfile.ZipFile(path) as z:
            xml = "\n".join(z.read(n).decode("utf-8") for n in sorted(z.namelist())
                            if n.startswith("word/") and n.endswith(".xml"))
        return html.unescape(re.sub(r"<[^>]+>", "", xml.replace("</w:p>", "\n")))
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None


def test_no_personal_names_in_the_repo() -> None:
    files = scope_files()
    rel = {p.relative_to(ROOT).as_posix() for p in files}
    # the scan covers what it should: this file, the plan with the roles, and the procedure .docx
    assert {"tests/test_no_personal_names.py", "docs/disbursement/PLAN.md",
            "docs/disbursement/DISB-ROUTE-001-procedure-v0.1.docx"} <= rel
    assert not any(r.startswith(EXCLUDED) for r in rel)
    hits = [f"{p.relative_to(ROOT).as_posix()}:{n}" for p in files if (text := file_text(p)) is not None
            for n in find_names(text)]
    assert hits == [], ("personal names found; use the role labels in docs/disbursement/PLAN.md (Roles): "
                        + ", ".join(hits))


@pytest.mark.parametrize(("text", "lines"), [
    ("Ask Zorblat about it.", [1]),
    ("first line\nZorblat's answer", [2]),           # a possessive
    ("Zorblat’s answer", [1]),                        # a curly apostrophe
    ("Dec 21 @QX\nDec 22 @ QX", [1, 2]),              # byline initials, with or without a space
    ("zorblat, ZORBLAT, Zorblatt, @QXY", []),         # case-sensitive, whole words only
])
def test_the_scanner_finds_planted_words(text: str, lines: list[int]) -> None:
    """The matcher, on an invented word and invented initials (so no real name is needed here)."""
    assert find_names(text, frozenset({_sha("Zorblat")}), frozenset({_sha("QX")})) == lines


def test_role_labels_are_not_flagged() -> None:
    labels = "Product lead, Business SME, Extraction engineer, Legacy engineer, Engine developer"
    assert find_names(labels) == []
