"""AST code facts for one source file: symbols, rule candidates and constants. No AI, no execution.

The AST decides what exists; the extractor agent must give every candidate a disposition.
Format: ARCHITECTURE §5. Candidate ID: `<path>:<symbol>:<line>`, one per (innermost symbol, line).

| AST node                                                    | candidate kind  |
|-------------------------------------------------------------|-----------------|
| `if`/`while` test, `x if c else y` test, comprehension `if`, |                 |
| `assert` test, any other outermost `and`/`or`/comparison    | condition       |
| `=`, `+=`, annotated `=`, `return` whose value has arithmetic|                 |
| (not `'...' % x` formatting) or a conditional value; `+=`    | calculation     |
| `raise`, `except` handler                                    | exception       |
| `TABLE[key]` / `TABLE.get(key)` on a module-level table or   |                 |
| a dict literal                                               | lookup          |
| module-level dict / list / set literal assignment            | constant_table  |

    python -m scripts.extract_code_facts --repo GR --path python/gilded_rose.py [--summary]
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import io
import re
import sys
import tokenize
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from scripts import jsonio

KINDS = ("condition", "calculation", "exception", "lookup", "constant_table")
MODULE = "<module>"
_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_LANGUAGES = {".py": "python"}


class FactsError(Exception):
    """The file cannot be turned into facts."""


# ── reading and hashing ────────────────────────────────────────────────────────────────


def read_source(snapshot_root: str | Path, path: str) -> tuple[bytes, str, list[str]]:
    """(raw bytes, decoded text, lines without line endings)."""
    raw = (Path(snapshot_root) / path).read_bytes()
    encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
    text = raw.decode("utf-8" if encoding == "utf-8-sig" else encoding)
    text = text.lstrip("﻿")
    lines = re.split(r"\r\n|\r|\n", text)
    if lines and lines[-1] == "":
        lines.pop()
    return raw, text, lines


def span_hash(lines: list[str], start: int, end: int) -> str:
    """sha256 of lines start..end (1-based, inclusive), trailing whitespace stripped, joined by \\n."""
    body = "\n".join(line.rstrip() for line in lines[max(start, 1) - 1:end])
    return "sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest()


def numbered_source(snapshot_root: str | Path, path: str) -> str:
    """Each line as `f"{n:>4}| {text}"`, one per line, with a trailing newline."""
    _, _, lines = read_source(snapshot_root, path)
    return "".join(f"{n:>4}| {text}\n" for n, text in enumerate(lines, 1))


# ── small AST helpers ──────────────────────────────────────────────────────────────────


def _dotted(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else None
    return None


def _children(node: ast.AST) -> list[ast.AST]:
    """Child nodes in source order (a dict's keys and values interleaved, as written)."""
    kids = list(ast.iter_child_nodes(node))
    return sorted(kids, key=lambda k: (getattr(k, "lineno", 0), getattr(k, "col_offset", 0)))


def _dedupe(items: list[Any]) -> list[Any]:
    seen, out = set(), []
    for x in items:
        k = (type(x).__name__, x)
        if k not in seen:
            seen.add(k)
            out.append(x)
    return out


def names_read(node: ast.AST) -> list[str]:
    """Dotted names read inside `node`, in source order. A called function's own name is not
    a read (it's in the symbol's `calls`), but the object of a method call is."""
    out: list[str] = []

    def rec(n: ast.AST) -> None:
        if isinstance(n, (ast.Name, ast.Attribute)) and isinstance(n.ctx, ast.Load):
            d = _dotted(n)
            if d:
                out.append(d)
                return
        if isinstance(n, ast.Call):
            if isinstance(n.func, ast.Attribute):
                rec(n.func.value)
            elif not isinstance(n.func, ast.Name):
                rec(n.func)
            for a in n.args:
                rec(a)
            for k in n.keywords:
                rec(k.value)
            return
        for c in _children(n):
            rec(c)

    rec(node)
    return _dedupe(out)


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def constants_in(node: ast.AST, skip: set[int]) -> list[Any]:
    """Numeric and string constants in `node`, in source order; `-1` is the constant -1.
    f-string fragments and docstrings (ids in `skip`) are left out."""
    out: list[Any] = []

    def rec(n: ast.AST) -> None:
        if id(n) in skip:
            return
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub) and isinstance(n.operand, ast.Constant) \
                and _is_number(n.operand.value):
            out.append(-n.operand.value)
            return
        if isinstance(n, ast.Constant) and (_is_number(n.value) or isinstance(n.value, str)):
            out.append(n.value)
            return
        if isinstance(n, ast.JoinedStr):
            for v in n.values:
                if isinstance(v, ast.FormattedValue):
                    rec(v.value)
            return
        for c in _children(n):
            rec(c)

    rec(node)
    return _dedupe(out)


def _is_string_format(n: ast.BinOp) -> bool:
    return isinstance(n.op, ast.Mod) and isinstance(n.left, (ast.Constant, ast.JoinedStr)) and \
        isinstance(getattr(n.left, "value", ""), str)


def has_arithmetic(node: ast.AST) -> bool:
    """True when `node` contains arithmetic (other than `'...' % x` formatting) or a conditional value."""
    for n in ast.walk(node):
        if isinstance(n, ast.BinOp) and not _is_string_format(n):
            return True
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)) \
                and not isinstance(n.operand, ast.Constant):
            return True
        if isinstance(n, ast.IfExp):
            return True
    return False


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, *_DEFS)) and n.body:
            first = n.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) \
                    and isinstance(first.value.value, str):
                ids.add(id(first.value))
    return ids


def _params(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    a = fn.args
    names = [x.arg for x in a.posonlyargs + a.args]
    if a.vararg:
        names.append(a.vararg.arg)
    names += [x.arg for x in a.kwonlyargs]
    if a.kwarg:
        names.append(a.kwarg.arg)
    return names


def _own_nodes(body: list[ast.stmt]) -> Iterator[ast.AST]:
    """All nodes in `body`, not descending into nested functions or classes."""
    stack = list(reversed(body))
    while stack:
        n = stack.pop()
        yield n
        if isinstance(n, _DEFS):
            continue
        stack.extend(reversed(list(ast.iter_child_nodes(n))))


def _calls(body: list[ast.stmt]) -> list[str]:
    calls = set()
    for n in _own_nodes(body):
        if isinstance(n, ast.Call):
            d = _dotted(n.func)
            if d:
                calls.add(d)
    return sorted(calls)


# ── the collector ──────────────────────────────────────────────────────────────────────


class _Facts:
    def __init__(self, path: str, lines: list[str], tree: ast.Module):
        self.path = path
        self.lines = lines
        self.tree = tree
        self.skip = _docstring_ids(tree)
        self.symbols: list[dict[str, Any]] = []
        self.cands: dict[tuple[str, int], dict[str, Any]] = {}
        self.consts: dict[tuple[str, int, str, Any], dict[str, Any]] = {}
        self.tables = self._module_tables()

    def _module_tables(self) -> set[str]:
        names = set()
        for stmt in self.tree.body:
            targets = stmt.targets if isinstance(stmt, ast.Assign) else \
                [stmt.target] if isinstance(stmt, ast.AnnAssign) and stmt.value is not None else []
            value = getattr(stmt, "value", None)
            if isinstance(value, (ast.Dict, ast.List, ast.Set)):
                names.update(t.id for t in targets if isinstance(t, ast.Name))
        return names

    # candidates
    def add(self, symbol: str, line: int, kind: str, names: list[str], constants: list[Any]) -> None:
        c = self.cands.setdefault((symbol, line), {"kinds": set(), "names": [], "constants": []})
        c["kinds"].add(kind)
        c["names"] = _dedupe(c["names"] + names)
        c["constants"] = _dedupe(c["constants"] + constants)

    def add_from(self, symbol: str, line: int, kind: str, *nodes: ast.AST) -> None:
        names, consts = [], []
        for n in nodes:
            names += names_read(n)
            consts += constants_in(n, self.skip)
        self.add(symbol, line, kind, names, consts)

    # symbols
    def add_symbol(self, name: str, kind: str, start: int, end: int, params: list[str],
                   calls: list[str]) -> None:
        self.symbols.append({"name": name, "kind": kind, "lines": {"start": start, "end": end},
                             "span_hash": span_hash(self.lines, start, end), "params": params,
                             "calls": calls})

    def run(self) -> None:
        n = len(self.lines)
        self.add_symbol(MODULE, "module", 1 if n else 0, n, [], _calls(self.tree.body))
        for stmt in self.tree.body:
            value = getattr(stmt, "value", None)
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and \
                    isinstance(value, (ast.Dict, ast.List, ast.Set)):
                self.add_from(MODULE, stmt.lineno, "constant_table", value)
            self.visit(stmt, MODULE, in_class=False, in_test=False)

    def visit(self, node: ast.AST, sym: str, in_class: bool, in_test: bool) -> None:
        if id(node) in self.skip:
            return
        if isinstance(node, _DEFS):
            self.visit_def(node, sym, in_class)
            return
        handled_children = False

        if isinstance(node, (ast.If, ast.While)):
            self.add_from(sym, node.test.lineno, "condition", node.test)
            self.visit(node.test, sym, in_class, True)
            for child in node.body + node.orelse:
                self.visit(child, sym, in_class, False)
            return
        if isinstance(node, ast.IfExp):
            self.add_from(sym, node.test.lineno, "condition", node.test)
            self.visit(node.test, sym, in_class, True)
            self.visit(node.body, sym, in_class, in_test)
            self.visit(node.orelse, sym, in_class, in_test)
            return
        if isinstance(node, ast.comprehension):
            for cond in node.ifs:
                self.add_from(sym, cond.lineno, "condition", cond)
            self.visit(node.target, sym, in_class, in_test)
            self.visit(node.iter, sym, in_class, in_test)
            for cond in node.ifs:
                self.visit(cond, sym, in_class, True)
            return
        if isinstance(node, ast.Assert):
            self.add_from(sym, node.test.lineno, "condition", node.test)
            self.visit(node.test, sym, in_class, True)
            if node.msg is not None:
                self.visit(node.msg, sym, in_class, False)
            return
        if isinstance(node, (ast.BoolOp, ast.Compare)) and not in_test:
            self.add_from(sym, node.lineno, "condition", node)
            for child in ast.iter_child_nodes(node):
                self.visit(child, sym, in_class, True)
            return

        if isinstance(node, ast.AugAssign):
            self.add_from(sym, node.lineno, "calculation", node.target, node.value)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.Return)) and node.value is not None \
                and has_arithmetic(node.value):
            self.add_from(sym, node.lineno, "calculation", node.value)
        elif isinstance(node, ast.Raise):
            parts = [n for n in (node.exc, node.cause) if n is not None]
            self.add_from(sym, node.lineno, "exception", *parts)
        elif isinstance(node, ast.ExceptHandler):
            self.add_from(sym, node.lineno, "exception", *([node.type] if node.type is not None else []))
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load) and (
                isinstance(node.value, ast.Dict)
                or isinstance(node.value, ast.Name) and node.value.id in self.tables):
            self.add_from(sym, node.lineno, "lookup", node)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" \
                and isinstance(node.func.value, ast.Name) and node.func.value.id in self.tables:
            self.add_from(sym, node.lineno, "lookup", node)

        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) \
                and isinstance(node.operand, ast.Constant) and _is_number(node.operand.value):
            self.add_constant(sym, node.lineno, -node.operand.value)
            handled_children = True
        elif isinstance(node, ast.Constant) and (_is_number(node.value) or isinstance(node.value, str)):
            self.add_constant(sym, node.lineno, node.value)
        elif isinstance(node, ast.JoinedStr):
            for v in node.values:
                if isinstance(v, ast.FormattedValue):
                    self.visit(v.value, sym, in_class, in_test)
            handled_children = True

        if not handled_children:
            for child in ast.iter_child_nodes(node):
                self.visit(child, sym, in_class, in_test)

    def visit_def(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef, sym: str,
                  in_class: bool) -> None:
        qual = node.name if sym == MODULE else f"{sym}.{node.name}"
        for d in node.decorator_list:
            self.visit(d, sym, in_class, False)
        if isinstance(node, ast.ClassDef):
            for b in node.bases + [k.value for k in node.keywords]:
                self.visit(b, sym, in_class, False)
            self.add_symbol(qual, "class", node.lineno, node.end_lineno, [], _calls(node.body))
        else:
            kind = "method" if in_class else "function"
            self.add_symbol(qual, kind, node.lineno, node.end_lineno, _params(node), _calls(node.body))
            for dflt in node.args.defaults + [d for d in node.args.kw_defaults if d is not None]:
                self.visit(dflt, qual, False, False)  # on the def line: part of the function
        for stmt in node.body:
            self.visit(stmt, qual, isinstance(node, ast.ClassDef), False)

    def add_constant(self, sym: str, line: int, value: Any) -> None:
        self.consts.setdefault((sym, line, type(value).__name__, value),
                               {"value": value, "line": line, "symbol": sym})


def _const_sort(c: dict[str, Any]) -> tuple:
    v = c["value"]
    is_str = isinstance(v, str)
    return (c["line"], c["symbol"], 1 if is_str else 0, 0 if is_str else v, str(v))


def facts_for_file(snapshot_root: str | Path, path: str) -> dict[str, Any]:
    """Symbols, candidates and constants for one file (ARCHITECTURE §5). Deterministic."""
    language = _LANGUAGES.get(Path(path).suffix)
    if language is None:
        raise FactsError(f"{path}: no parser for {Path(path).suffix!r} files yet")
    raw, text, lines = read_source(snapshot_root, path)
    try:
        tree = ast.parse(text, filename=path)
    except SyntaxError as e:
        raise FactsError(f"{path}: does not parse as Python 3: {e.msg} (line {e.lineno})") from None
    f = _Facts(path, lines, tree)
    f.run()
    candidates = [{"id": f"{path}:{sym}:{line}", "symbol": sym, "line": line, "kinds": sorted(c["kinds"]),
                   "code": lines[line - 1].strip() if 0 < line <= len(lines) else "",
                   "names": c["names"], "constants": c["constants"]}
                  for (sym, line), c in f.cands.items()]
    return {
        "path": path,
        "language": language,
        "file_sha256": hashlib.sha256(raw).hexdigest(),
        "line_count": len(lines),
        "symbols": sorted(f.symbols, key=lambda s: (s["lines"]["start"], s["lines"]["end"], s["name"])),
        "candidates": sorted(candidates, key=lambda c: (c["line"], c["symbol"])),
        "constants": sorted(f.consts.values(), key=_const_sort),
    }


# ── CLI ────────────────────────────────────────────────────────────────────────────────


def _snapshot_root(repo_key: str) -> Path:
    from scripts.snapshot_repo import repo_config, snapshot_dir

    root = snapshot_dir(repo_key, repo_config(repo_key)["commit"])
    if not root.is_dir():
        raise FactsError(f"no snapshot at {root}: "
                         f"run `python -m scripts.snapshot_repo --repo {repo_key}` first")
    return root


def summary(facts: dict[str, Any]) -> str:
    out = [f"{facts['path']}: {facts['line_count']} lines, {len(facts['symbols'])} symbols, "
           f"{len(facts['candidates'])} candidates, {len(facts['constants'])} constants", "",
           "symbols:"]
    out += [f"  {s['lines']['start']:>4}–{s['lines']['end']:<4} {s['kind']:<8} {s['name']}"
            for s in facts["symbols"]]
    out += ["", "candidates:"]
    out += [f"  {c['line']:>4}  {','.join(c['kinds']):<24} {c['symbol']:<28} {c['code']}"
            for c in facts["candidates"]]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.extract_code_facts",
                                     description="Print AST facts (symbols, candidates, constants) "
                                                 "for one file.")
    parser.add_argument("--repo", required=True, help="repo key, e.g. GR (reads its snapshot)")
    parser.add_argument("--path", required=True, help="repo-relative path, e.g. python/gilded_rose.py")
    parser.add_argument("--root", help="snapshot root to read instead of the repo's pinned snapshot")
    parser.add_argument("--summary", action="store_true", help="print a readable table instead of JSON")
    parser.add_argument("--numbered", action="store_true", help="print the numbered source instead")
    args = parser.parse_args(argv)
    try:
        root = Path(args.root) if args.root else _snapshot_root(args.repo)
        if args.numbered:
            print(numbered_source(root, args.path), end="")
            return 0
        facts = facts_for_file(root, args.path)
    except (FactsError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(summary(facts) if args.summary else jsonio.dumps(facts), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
