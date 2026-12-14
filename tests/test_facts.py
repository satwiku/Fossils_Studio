import hashlib
import textwrap

import pytest

from scripts import jsonio
from scripts.extract_code_facts import FactsError, facts_for_file, numbered_source, span_hash
from scripts.snapshot_repo import repo_config, snapshot_dir

GR_ROOT = snapshot_dir("GR", repo_config("GR")["commit"])
needs_gr = pytest.mark.skipif(not GR_ROOT.is_dir(),
                              reason="no GR snapshot: run scripts.snapshot_repo --repo GR")
GR_FILES = ["python/gilded_rose.py", "python/tests/__init__.py", "python/tests/conftest.py",
            "python/tests/test_gilded_rose.py", "python/tests/test_gilded_rose_approvals.py",
            "python/texttest_fixture.py"]


def _symbol(facts, name):
    return next(s for s in facts["symbols"] if s["name"] == name)


# ── Gilded Rose (the plan's checks) ────────────────────────────────────────────────────


@needs_gr
def test_gr_update_quality_symbol_and_candidates():
    f = facts_for_file(GR_ROOT, "python/gilded_rose.py")
    assert f["line_count"] == 46 and f["language"] == "python"
    uq = _symbol(f, "GildedRose.update_quality")
    assert uq["lines"] == {"start": 8, "end": 36}
    assert uq["kind"] == "method" and uq["params"] == ["self"]
    lines = {c["line"] for c in f["candidates"] if c["symbol"] == "GildedRose.update_quality"}
    assert {10, 11, 13, 15, 16, 18, 21, 24, 25, 26, 33, 36} <= lines
    consts = {c["value"] for c in f["constants"] if c["symbol"] == "GildedRose.update_quality"}
    assert {0, 50, 11, 6} <= consts
    assert "Aged Brie" in consts
    assert _symbol(f, "Item.__init__")["kind"] == "method"
    assert _symbol(f, "Item.__repr__")["lines"] == {"start": 45, "end": 46}


@needs_gr
def test_gr_candidate_details():
    f = facts_for_file(GR_ROOT, "python/gilded_rose.py")
    by_line = {c["line"]: c for c in f["candidates"]}
    c10 = by_line[10]
    assert c10["id"] == "python/gilded_rose.py:GildedRose.update_quality:10"
    assert c10["kinds"] == ["condition"]
    assert c10["names"] == ["item.name"]
    assert c10["constants"] == ["Aged Brie", "Backstage passes to a TAFKAL80ETC concert"]
    assert c10["code"].startswith('if item.name != "Aged Brie"')
    assert by_line[33]["kinds"] == ["calculation"] and by_line[33]["names"] == ["item.quality"]
    # Item: plumbing and string formatting are not candidates
    assert not [c for c in f["candidates"] if c["symbol"].startswith("Item.")]
    # the span hash is the documented definition
    src = (GR_ROOT / "python/gilded_rose.py").read_text().split("\n")
    body = "\n".join(line.rstrip() for line in src[7:36])
    assert _symbol(f, "GildedRose.update_quality")["span_hash"] == \
        "sha256:" + hashlib.sha256(body.encode()).hexdigest()


@needs_gr
@pytest.mark.parametrize("path", GR_FILES[1:])
def test_gr_other_files_produce_facts(path):
    f = facts_for_file(GR_ROOT, path)
    assert f["symbols"][0]["name"] == "<module>"
    if f["line_count"]:  # test files and the demo script: symbols, and candidates for their own logic
        assert len(f["symbols"]) >= 2
    else:  # empty files: nothing to dispose of, so the agent is skipped
        assert f["candidates"] == [] and f["constants"] == []


@needs_gr
def test_gr_texttest_fixture_candidates():
    f = facts_for_file(GR_ROOT, "python/texttest_fixture.py")
    assert [(c["line"], c["symbol"], c["kinds"]) for c in f["candidates"]] == [
        (22, "main", ["condition"]), (23, "main", ["calculation"]), (33, "<module>", ["condition"])]


@needs_gr
@pytest.mark.parametrize("path", GR_FILES)
def test_gr_facts_are_byte_identical_twice(path):
    assert jsonio.dumps(facts_for_file(GR_ROOT, path)) == jsonio.dumps(facts_for_file(GR_ROOT, path))


@needs_gr
def test_gr_numbered_source():
    text = numbered_source(GR_ROOT, "python/gilded_rose.py")
    lines = text.splitlines()
    assert len(lines) == 46 and text.endswith("\n")
    assert lines[7] == "   8|     def update_quality(self):"


# ── synthetic files: one rule each ─────────────────────────────────────────────────────


def _facts(tmp_path, source, path="pkg/mod.py"):
    p = tmp_path / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(source))
    return facts_for_file(tmp_path, path)


def _cands(f):
    return {(c["symbol"], c["line"]): c["kinds"] for c in f["candidates"]}


def test_symbols_qualified_names_and_kinds(tmp_path):
    f = _facts(tmp_path, '''\
        """Module docstring."""
        class Outer:
            """Class docstring."""
            class Inner:
                def m(self, a, *rest, k=1, **kw):
                    return helper(a)
        def outer(x):
            def inner(y):
                return y
            return inner(x)
        async def aw():
            pass
        ''')
    got = {(s["name"], s["kind"]) for s in f["symbols"]}
    assert got == {("<module>", "module"), ("Outer", "class"), ("Outer.Inner", "class"),
                   ("Outer.Inner.m", "method"), ("outer", "function"), ("outer.inner", "function"),
                   ("aw", "function")}
    m = _symbol(f, "Outer.Inner.m")
    assert m["params"] == ["self", "a", "rest", "k", "kw"]
    assert m["calls"] == ["helper"]
    assert _symbol(f, "outer")["calls"] == ["inner"]  # not the nested function's calls
    assert f["constants"] == [{"line": 5, "symbol": "Outer.Inner.m", "value": 1}]  # docstrings skipped


def test_conditions_one_per_line_and_kinds(tmp_path):
    f = _facts(tmp_path, '''\
        def f(a, b, xs):
            if (a > 1 and
                    b < 2):
                pass
            while a != b:
                a += 1
            ok = a == b
            v = 1 if a else 2
            ys = [x for x in xs if x > 0]
            assert a >= 0, "neg"
            return a % b
        ''')
    assert _cands(f) == {
        ("f", 2): ["condition"],          # one candidate for the multi-line test
        ("f", 5): ["condition"],
        ("f", 6): ["calculation"],        # +=
        ("f", 7): ["condition"],          # standalone comparison
        ("f", 8): ["calculation", "condition"],
        ("f", 9): ["condition"],          # comprehension filter
        ("f", 10): ["condition"],         # assert
        ("f", 11): ["calculation"],       # % on numbers is arithmetic
    }


def test_exceptions_lookups_and_tables(tmp_path):
    f = _facts(tmp_path, '''\
        RATES = {"a": 0.1, "b": 0.2}
        CODES = ["X1", "X2"]
        PLAIN = 5
        def g(k, d):
            try:
                r = RATES[k]
                s = RATES.get(k, 0)
                t = d[k]
            except KeyError:
                raise ValueError("bad key")
            return "%s!" % k
        ''')
    assert _cands(f) == {
        ("<module>", 1): ["constant_table"],
        ("<module>", 2): ["constant_table"],
        ("g", 6): ["lookup"],
        ("g", 7): ["lookup"],
        ("g", 9): ["exception"],
        ("g", 10): ["exception"],
        # line 8: subscript on a parameter is not a lookup; line 11: string formatting is not arithmetic
    }
    by = {(c["symbol"], c["line"]): c for c in f["candidates"]}
    assert by[("<module>", 1)]["constants"] == ["a", 0.1, "b", 0.2]
    assert by[("g", 6)]["names"] == ["RATES", "k"]


def test_negative_constants_and_fstrings(tmp_path):
    f = _facts(tmp_path, '''\
        def h(x):
            y = x - -1
            return f"{x * 2} items"
        ''')
    values = [(c["line"], c["value"]) for c in f["constants"]]
    assert (2, -1) in values and (2, 1) not in values
    assert (3, 2) in values and (3, " items") not in values


def test_span_hash_definition():
    lines = ["a  ", "b\t", "c"]
    assert span_hash(lines, 1, 2) == "sha256:" + hashlib.sha256(b"a\nb").hexdigest()


def test_crlf_and_bom_files(tmp_path):
    p = tmp_path / "w.py"
    p.write_bytes(b"\xef\xbb\xbfdef f(a):\r\n    if a:\r\n        return a + 1\r\n")
    f = facts_for_file(tmp_path, "w.py")
    assert f["line_count"] == 3
    assert _cands(f) == {("f", 2): ["condition"], ("f", 3): ["calculation"]}


def test_unsupported_and_broken_files(tmp_path):
    (tmp_path / "a.java").write_text("class A {}")
    with pytest.raises(FactsError, match="no parser"):
        facts_for_file(tmp_path, "a.java")
    (tmp_path / "b.py").write_text("print 'py2'\n")
    with pytest.raises(FactsError, match="does not parse"):
        facts_for_file(tmp_path, "b.py")
