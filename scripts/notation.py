"""Rule notation: parse, validate, evaluate and render the `logic` block of a Rule Card.

Reference implementation. The notation is a safe subset of Python expression syntax
that uses business names (the adapter's INPUTS / OUTPUTS and the card's own defines).

    logic = {
      "kind": "decision" | "calculation" | "classification" | "invariant",
      "applies_when": "<predicate>",            # optional; card is skipped when False
      "define": {"name": "<expr>", ...},        # optional; evaluated in dependency order
      "hit_policy": "first" | "unique",         # decision / classification
      "rules": [{"when": "<predicate>", "then": {"<output>": "<expr>"}},
                {"otherwise": true, "then": {...}}],
      "result": {"<output>": "<expr>"},         # calculation
      "holds": "<predicate>",                   # invariant (may use outputs)
      "requires": [{"expr": "<predicate>", "enforced": false}],
    }

Names visible inside an expression: the case inputs, the outputs of every rule in the
card's depends_on (evaluated first, recursively), the card's defines, and for invariants
the observed outputs of the real code.

JSON objects have no guaranteed key order, so the order in which `define` entries are
written never changes a card's meaning: they are evaluated in dependency order (a
topological sort by the names each entry reads; DECISIONS D47). A cycle among defines,
or (when the outside names are known) a define that reads a name that is never defined,
is a validation problem.
"""
from __future__ import annotations

import ast
import math
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

SAFE_FUNCS: Dict[str, Callable] = {
    "min": min, "max": max, "abs": abs, "round": round,
    "floor": math.floor, "ceil": math.ceil, "len": len, "sum": sum,
}

_ALLOWED = (
    ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.BinOp, ast.Add, ast.Sub, ast.Mult,
    ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.UnaryOp, ast.USub, ast.UAdd, ast.Not,
    ast.Compare, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
    ast.IfExp, ast.Name, ast.Load, ast.Constant, ast.Call, ast.List, ast.Tuple,
)


class NotationError(ValueError):
    """Raised when an expression is not valid rule notation."""


def parse(expr: str) -> ast.Expression:
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as e:
        raise NotationError(f"syntax error in {expr!r}: {e.msg}") from None
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise NotationError(f"{type(node).__name__} is not allowed in {expr!r}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in SAFE_FUNCS or node.keywords:
                raise NotationError(f"only {sorted(SAFE_FUNCS)} may be called in {expr!r}")
    return tree


def names_used(expr: str) -> set:
    tree = parse(expr)
    calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call)}
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - calls


def evaluate(expr: str, env: Mapping[str, Any]) -> Any:
    tree = parse(expr)
    missing = names_used(expr) - set(env)
    if missing:
        raise NotationError(f"unknown name(s) {sorted(missing)} in {expr!r}")
    code = compile(tree, "<notation>", "eval")
    return eval(code, {"__builtins__": {}, **SAFE_FUNCS}, dict(env))  # noqa: S307 (whitelisted AST)


def define_order(define: Mapping[str, str], known: Optional[Iterable[str]] = None) -> List[str]:
    """Return the define names in dependency order: each entry after every define it reads.

    Ties are broken by name, so the order never depends on how the JSON object was written.
    Raises NotationError on a cycle (including an entry that reads itself) and, when `known`
    (the names available from outside: inputs, parameters, dependency outputs...) is given,
    on an entry that reads a name that is neither known nor defined."""
    names = set(define)
    reads: Dict[str, set] = {n: names_used(define[n]) for n in sorted(names)}
    if known is not None:
        visible = set(known) | names
        for n in sorted(names):
            missing = sorted(reads[n] - visible)
            if missing:
                verb = "is" if len(missing) == 1 else "are"
                raise NotationError(f"define {n!r} reads {missing}, which {verb} never defined"
                                    " (not an input, parameter, dependency output or define)")
    deps = {n: reads[n] & names for n in reads}
    order: List[str] = []
    done: set = set()
    while len(order) < len(deps):
        ready = [n for n in sorted(deps) if n not in done and deps[n] <= done]
        if not ready:
            left = sorted(n for n in deps if n not in done)
            raise NotationError(f"define entries form a cycle: {_cycle(deps, left)}"
                                f" (entries involved: {left})")
        order.append(ready[0])
        done.add(ready[0])
    return order


def _cycle(deps: Mapping[str, set], left: List[str]) -> str:
    """Describe one cycle among the remaining define entries, e.g. 'a -> b -> a'."""
    path = [left[0]]
    while True:
        nxt = sorted(d for d in deps[path[-1]] if d in left)[0]
        if nxt in path:
            return " -> ".join(path[path.index(nxt):] + [nxt])
        path.append(nxt)


def validate_logic(logic: Mapping[str, Any], known: Optional[Iterable[str]] = None) -> list:
    """Return a list of problems (empty when the logic block is well formed).

    `known` is the set of names available to the card from outside its own defines (inputs,
    parameters, dependency outputs, and for invariants the observed outputs). When given,
    a define that reads a name that is never defined is a problem; a cycle among defines
    is always one."""
    problems = []
    kind = logic.get("kind")
    if kind not in {"decision", "calculation", "classification", "invariant"}:
        problems.append(f"unknown kind {kind!r}")
    exprs = []
    if "applies_when" in logic:
        exprs.append(logic["applies_when"])
    exprs += list(logic.get("define", {}).values())
    for r in logic.get("rules", []):
        if "when" in r:
            exprs.append(r["when"])
        exprs += list(r.get("then", {}).values())
    exprs += list(logic.get("result", {}).values())
    if "holds" in logic:
        exprs.append(logic["holds"])
    exprs += [q["expr"] for q in logic.get("requires", [])]
    for e in exprs:
        try:
            parse(e)
        except NotationError as err:
            problems.append(str(err))
    if not problems and logic.get("define"):
        try:
            define_order(logic["define"], known)
        except NotationError as err:
            problems.append(str(err))
    if kind in {"decision", "classification"} and not logic.get("rules"):
        problems.append("decision/classification needs rules")
    if kind == "calculation" and not logic.get("result"):
        problems.append("calculation needs result")
    if kind == "invariant" and "holds" not in logic:
        problems.append("invariant needs holds")
    return problems


class Evaluator:
    """Evaluates cards on one case, resolving depends_on recursively."""

    def __init__(self, cards: Mapping[str, Mapping[str, Any]]):
        self.cards = cards  # id (or draft_ref) -> card

    def run(self, card_id: str, inputs: Mapping[str, Any],
            observed: Optional[Mapping[str, Any]] = None, _stack: tuple = ()) -> Optional[Dict[str, Any]]:
        """Return the card's outputs for this case, {'holds': bool} for invariants,
        or None when applies_when is False."""
        if card_id in _stack:
            raise NotationError(f"dependency cycle: {' -> '.join(_stack + (card_id,))}")
        card = self.cards[card_id]
        env: Dict[str, Any] = {p["name"]: p["value"] for p in card.get("parameters", [])}
        env.update(inputs)
        for dep in card.get("depends_on", []):
            out = self.run(dep, inputs, observed, _stack + (card_id,))
            if out:
                env.update({k: v for k, v in out.items() if k != "holds"})
        logic = card["logic"]
        if logic["kind"] == "invariant" and observed:
            env.update(observed)
        if "applies_when" in logic and not evaluate(logic["applies_when"], env):
            return None
        define = logic.get("define", {})
        for name in define_order(define):
            env[name] = evaluate(define[name], env)
        kind = logic["kind"]
        if kind == "invariant":
            return {"holds": bool(evaluate(logic["holds"], env))}
        if kind == "calculation":
            return {k: evaluate(e, env) for k, e in logic["result"].items()}
        matches = []
        for r in logic["rules"]:
            if r.get("otherwise") or evaluate(r["when"], env):
                matches.append(r)
                if logic.get("hit_policy", "first") == "first":
                    break
        if logic.get("hit_policy") == "unique" and len([m for m in matches if not m.get("otherwise")]) > 1:
            raise NotationError(f"{card_id}: more than one rule matched under hit policy 'unique'")
        if not matches:
            raise NotationError(f"{card_id}: no rule matched and no otherwise line")
        return {k: evaluate(e, env) for k, e in matches[0]["then"].items()}


_SYM = {ast.Add: "+", ast.Sub: "−", ast.Mult: "×", ast.Div: "÷", ast.FloorDiv: "div", ast.Mod: "mod",
        ast.Pow: "^", ast.Eq: "=", ast.NotEq: "≠", ast.Lt: "<", ast.LtE: "≤", ast.Gt: ">", ast.GtE: "≥",
        ast.In: "∈", ast.NotIn: "∉", ast.And: "AND", ast.Or: "OR"}


def _prec(n) -> int:
    if isinstance(n, ast.IfExp):
        return 0
    if isinstance(n, ast.BoolOp):
        return 1 if isinstance(n.op, ast.Or) else 2
    if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
        return 3
    if isinstance(n, ast.Compare):
        return 4
    if isinstance(n, ast.BinOp):
        return 5 if isinstance(n.op, (ast.Add, ast.Sub)) else 8 if isinstance(n.op, ast.Pow) else 6
    if isinstance(n, ast.UnaryOp):
        return 7
    return 9


def render(expr: str) -> str:
    """Pretty form for the generated markdown: × ÷ ≤ ≥ ≠ ∈ AND OR NOT, minimal brackets."""
    def wrap(child, parent_prec, right_side=False):
        s = r(child)
        p = _prec(child)
        return f"({s})" if p < parent_prec or (right_side and p == parent_prec and p in (5, 6)) else s

    def r(n):
        if isinstance(n, ast.Expression):
            return r(n.body)
        if isinstance(n, ast.BinOp):
            p = _prec(n)
            return f"{wrap(n.left, p)} {_SYM[type(n.op)]} {wrap(n.right, p, True)}"
        if isinstance(n, ast.BoolOp):
            p = _prec(n)
            return f" {_SYM[type(n.op)]} ".join(wrap(v, p + 1) for v in n.values)
        if isinstance(n, ast.UnaryOp):
            return ("NOT " if isinstance(n.op, ast.Not) else "−") + wrap(n.operand, _prec(n))
        if isinstance(n, ast.Compare):
            s = wrap(n.left, 5)
            for op, c in zip(n.ops, n.comparators):
                s += f" {_SYM[type(op)]} {wrap(c, 5)}"
            return s
        if isinstance(n, ast.IfExp):
            return f"{wrap(n.body, 1)} IF {wrap(n.test, 1)} ELSE {wrap(n.orelse, 0)}"
        if isinstance(n, ast.Call):
            return f"{n.func.id}(" + ", ".join(r(a) for a in n.args) + ")"
        if isinstance(n, (ast.List, ast.Tuple)):
            return "{" + ", ".join(r(e) for e in n.elts) + "}"
        if isinstance(n, ast.Constant):
            return repr(n.value) if isinstance(n.value, str) else str(n.value)
        return n.id
    return r(parse(expr))
