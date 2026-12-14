"""Evidence check: gates E1–E7 for draft Rule Cards (skills/evidence-grounding.md).

The agent's reading of the code is never trusted: E7 runs the real code (through the adapter,
in a subprocess) and the card's notation on the same cases and compares the results.

| Gate | Fails when |
|------|-----------|
| E1 schema       | the card doesn't validate against rule-card.schema.json |
| E2 location     | path not in the snapshot, symbol not in the facts, or lines outside the symbol |
| E3 candidates   | a covers_candidates ID doesn't exist or lies outside source.lines |
| E4 notation     | logic doesn't parse, or uses a name that isn't allowed (skills/rule-notation.md) |
| E5 dependencies | a depends_on entry doesn't resolve (to a draft here or an approved card), or a cycle |
| E6 vectors      | fewer than 3 vectors, or a vector with unknown, missing or wrongly typed inputs |
| E7 behaviour    | on any case the notation differs from the real code, or an invariant is false |

E7 needs E4, E5 and E6; when one of them fails, E7 is reported as skipped (`passed: null`).
A gate passes only when `passed is True`.

    python -m scripts.check_evidence --repo GR --card draft.json
    python -m scripts.check_evidence --repo GR --extraction response.json
"""
from __future__ import annotations

import argparse
import copy
import math
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from scripts import jsonio
from scripts.harness import build_cases, run_cases
from scripts.notation import Evaluator, NotationError, names_used, validate_logic
from scripts.schema_tools import validate_card

GATES = ("E1", "E2", "E3", "E4", "E5", "E6", "E7")
MAX_MISMATCHES = 5
FROZEN = ("approved", "approved_with_edits")
STORE_ID_RE = re.compile(r"^[A-Z]{2,6}-R[0-9]{3}$")
CANDIDATE_RE = re.compile(r"^(.+):(.+):([0-9]+)$")
NOT_A_RULE_RE = re.compile(r"^(plumbing|presentation|io|test_or_fixture|dead_code)(:\s*\S.*)?$")
DUPLICATE_RE = re.compile(r"^duplicate_of:(\S+)$")
ERROR_PREFIX = "error:"
UNOBSERVABLE = "unobservable: verified through dependents"
_TYPE_OK = {
    "int": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "float": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "decimal": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "str": lambda v: isinstance(v, str),
    "bool": lambda v: isinstance(v, bool),
    "date": lambda v: isinstance(v, str),
    "list": lambda v: isinstance(v, list),
}


@dataclass
class EvidenceContext:
    """What a card is checked against.

    facts: extract_code_facts output for the card's file. meta: harness.load_adapter_meta.
    registry: cards `depends_on` may name: the other drafts of this extraction (by draft_ref)
    and Store cards (by id)."""
    facts: dict[str, Any]
    snapshot_root: Path
    adapter_path: Path
    meta: dict[str, Any]
    registry: dict[str, dict[str, Any]] = field(default_factory=dict)


def _gate(ok: bool | None, messages: list[str] | None = None) -> dict[str, Any]:
    return {"passed": ok, "messages": list(messages or [])}


def card_key(card: Mapping[str, Any]) -> str:
    return card.get("draft_ref") or card.get("id") or "?"


# ── E2, E3 ─────────────────────────────────────────────────────────────────────────────


def _e2(card: Mapping[str, Any], ctx: EvidenceContext) -> dict[str, Any]:
    src = card.get("source") or {}
    path, sym, lines = src.get("path"), src.get("symbol"), src.get("lines") or {}
    msgs = []
    if not path or not (Path(ctx.snapshot_root) / path).is_file():
        msgs.append(f"path {path!r} is not in the snapshot")
    elif path != ctx.facts.get("path"):
        msgs.append(f"path {path!r} is not the file being checked ({ctx.facts.get('path')!r})")
    symbols = {s["name"]: s for s in ctx.facts.get("symbols", [])}
    if sym not in symbols:
        msgs.append(f"symbol {sym!r} is not in the facts")
    else:
        s_lines = symbols[sym]["lines"]
        start, end = lines.get("start"), lines.get("end")
        if not (isinstance(start, int) and isinstance(end, int) and start <= end):
            msgs.append(f"source.lines {lines} is not a range")
        elif start < s_lines["start"] or end > s_lines["end"]:
            msgs.append(f"lines {start}–{end} fall outside {sym} ({s_lines['start']}–{s_lines['end']})")
    return _gate(not msgs, msgs)


def _e3(card: Mapping[str, Any], ctx: EvidenceContext) -> dict[str, Any]:
    known = {c["id"] for c in ctx.facts.get("candidates", [])}
    lines = (card.get("source") or {}).get("lines") or {}
    msgs = []
    cands = card.get("covers_candidates") or []
    if not cands:
        msgs.append("covers_candidates is empty")
    for cid in cands:
        m = CANDIDATE_RE.match(cid or "")
        if cid not in known:
            msgs.append(f"candidate {cid} does not exist in the facts")
        elif not m or not (lines.get("start", 0) <= int(m.group(3)) <= lines.get("end", -1)):
            msgs.append(f"candidate {cid} lies outside source.lines")
    return _gate(not msgs, msgs)


# ── E4 ─────────────────────────────────────────────────────────────────────────────────


def logic_outputs(card: Mapping[str, Any]) -> list[str]:
    """Names a card's logic assigns (result keys, then keys), in order."""
    logic = card.get("logic") or {}
    out = list((logic.get("result") or {}).keys())
    for r in logic.get("rules", []):
        out += list((r.get("then") or {}).keys())
    return list(dict.fromkeys(out))


def _dependency_outputs(card: Mapping[str, Any], registry: Mapping[str, Mapping[str, Any]]) -> set[str]:
    names: set[str] = set()
    for dep in card.get("depends_on", []):
        d = registry.get(dep)
        if d:
            names.update(f.get("name") for f in d.get("outputs", []) if f.get("name"))
            names.update(logic_outputs(d))
    return names


def _e4(card: Mapping[str, Any], ctx: EvidenceContext,
        registry: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    logic = card.get("logic") or {}
    params = {p.get("name") for p in card.get("parameters", []) if p.get("name")}
    base = set(ctx.meta["INPUTS"]) | params | _dependency_outputs(card, registry)
    if logic.get("kind") == "invariant":
        base |= set(ctx.meta["OUTPUTS"])
    msgs = list(validate_logic(logic, known=base))  # also: define cycles, undefined names (D47)
    if msgs:
        return _gate(False, msgs)

    def check(where: str, expr: str, allowed: set[str]) -> None:
        try:
            unknown = sorted(names_used(expr) - allowed)
        except NotationError as e:
            msgs.append(f"{where}: {e}")
            return
        if unknown:
            msgs.append(f"{where}: name(s) {unknown} are not allowed in {expr!r}")

    if "applies_when" in logic:
        check("applies_when", logic["applies_when"], base)  # evaluated before the defines
    defined = set(logic.get("define") or {})  # order-free: evaluated in dependency order (D47)
    for name, expr in sorted((logic.get("define") or {}).items()):
        check(f"define {name}", expr, base | defined)
    allowed = base | defined
    for i, r in enumerate(logic.get("rules", []), 1):
        if "when" in r:
            check(f"rules[{i}].when", r["when"], allowed)
        for out, expr in (r.get("then") or {}).items():
            check(f"rules[{i}].then.{out}", expr, allowed)
    for out, expr in (logic.get("result") or {}).items():
        check(f"result.{out}", expr, allowed)
    if "holds" in logic:
        check("holds", logic["holds"], allowed)
    for i, q in enumerate(logic.get("requires", []), 1):
        check(f"requires[{i}]", q.get("expr", ""), allowed)
    return _gate(not msgs, msgs)


# ── E5, E6 ─────────────────────────────────────────────────────────────────────────────


def _e5(card: Mapping[str, Any], registry: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    msgs = []
    me = card_key(card)
    for dep in card.get("depends_on", []):
        d = registry.get(dep)
        if d is None:
            msgs.append(f"depends_on {dep} does not resolve")
        elif STORE_ID_RE.match(dep) and d.get("status") not in FROZEN:
            msgs.append(f"depends_on {dep} is a Store card with status {d.get('status')!r}, not approved")
    # cycle through the registry, starting from this card
    stack: list[tuple[str, tuple[str, ...]]] = [(me, ())]
    seen_paths: set[str] = set()
    while stack:
        node, path = stack.pop()
        if node in path:
            cycle = " -> ".join(path[path.index(node):] + (node,))
            if cycle not in seen_paths:
                seen_paths.add(cycle)
                msgs.append(f"dependency cycle: {cycle}")
            continue
        n_card = card if node == me else registry.get(node)
        for dep in (n_card or {}).get("depends_on", []):
            if dep in registry or dep == me:
                stack.append((dep, path + (node,)))
    return _gate(not msgs, sorted(set(msgs), key=msgs.index))


def _e6(card: Mapping[str, Any], ctx: EvidenceContext) -> dict[str, Any]:
    vectors = card.get("test_vectors") or []
    inputs = ctx.meta["INPUTS"]
    msgs = []
    if len(vectors) < 3:
        msgs.append(f"{len(vectors)} test vector(s); at least 3 are needed")
    for i, v in enumerate(vectors, 1):
        given = v.get("inputs")
        if not isinstance(given, dict):
            msgs.append(f"vector {i}: inputs must be an object")
            continue
        unknown = sorted(set(given) - set(inputs))
        missing = sorted(set(inputs) - set(given))
        if unknown:
            msgs.append(f"vector {i}: unknown input(s) {unknown}")
        if missing:
            msgs.append(f"vector {i}: missing input(s) {missing}. Give every adapter input a value, "
                        "even inputs this card doesn't read: the check runs the real code on each vector")
        for name in sorted(set(given) & set(inputs)):
            typ = inputs[name].get("type")
            check = _TYPE_OK.get(typ)
            if check and not check(given[name]):
                msgs.append(f"vector {i}: {name}={given[name]!r} is not of type {typ}")
    return _gate(not msgs, msgs)


# ── E7 ─────────────────────────────────────────────────────────────────────────────────


def same_value(notation: Any, code: Any) -> bool:
    """ints and strings exact, floats relative 1e-9, None only equals None."""
    if notation is None or code is None:
        return notation is None and code is None
    if isinstance(notation, bool) or isinstance(code, bool):
        return type(notation) is type(code) and notation == code
    if isinstance(notation, (int, float)) and isinstance(code, (int, float)):
        if isinstance(notation, float) or isinstance(code, float):
            return notation == code or math.isclose(notation, code, rel_tol=1e-9, abs_tol=0.0)
        return notation == code
    return type(notation) is type(code) and notation == code


def _error_type(output: Mapping[str, Any]) -> str | None:
    err = output.get("__error__") if isinstance(output, Mapping) else None
    return str(err).split(":", 1)[0] if err is not None else None


def _compare(card_kind: str, result: Mapping[str, Any], code: Mapping[str, Any],
             observable: list[str]) -> tuple[bool | None, str]:
    """(True / False / None when nothing is observable, reason)."""
    if "__error__" in result:
        return False, f"notation failed: {result['__error__']}"
    if card_kind == "invariant":
        if _error_type(code):
            return False, f"code raised {code['__error__']}"
        return (True, "") if result.get("holds") else (False, "invariant is false")
    keys = [k for k in result if k in observable]
    if not keys:
        return None, ""
    err = _error_type(code)
    if err:
        expected = all(isinstance(result[k], str) and result[k] == ERROR_PREFIX + err for k in keys)
        return (True, "") if expected else (False, f"code raised {code['__error__']}")
    bad = [k for k in keys if k not in code or not same_value(result[k], code[k])]
    return (not bad), (f"differs on {bad}" if bad else "")


def _evaluate(ev: Evaluator, key: str, kind: str, case: Mapping[str, Any],
              code: Mapping[str, Any]) -> dict[str, Any] | None:
    observed = None if (kind != "invariant" or _error_type(code)) else code
    try:
        return ev.run(key, case, observed)
    except Exception as e:  # NotationError, or a runtime error such as ZeroDivisionError
        return {"__error__": f"{type(e).__name__}: {e}"}


def _e7(card: dict[str, Any], key: str, ctx: EvidenceContext,
        registry: Mapping[str, Mapping[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Returns (gate, extras: cases_checked, cases_applicable, mismatches, mismatch_count, test_vectors)."""
    kind = (card.get("logic") or {}).get("kind")
    observable = list(ctx.meta["OUTPUTS"])
    ev = Evaluator(registry)
    vectors = card.get("test_vectors") or []
    cases = build_cases(card, ctx.meta, ctx.facts, vectors)
    outputs = run_cases(ctx.adapter_path, ctx.snapshot_root, cases)
    applicable = checked = 0
    mismatches: list[dict[str, Any]] = []
    count = 0
    for case, code in zip(cases, outputs, strict=True):
        result = _evaluate(ev, key, kind, case, code)
        if result is None:
            continue
        applicable += 1
        ok, _ = _compare(kind, result, code, observable)
        if ok is None:
            continue
        checked += 1
        if not ok:
            count += 1
            if len(mismatches) < MAX_MISMATCHES:
                mismatches.append({"inputs": case, "code_output": code, "notation_output": result})

    filled = []
    vec_outputs = run_cases(ctx.adapter_path, ctx.snapshot_root, [v["inputs"] for v in vectors])
    outside = []
    for i, (v, code) in enumerate(zip(vectors, vec_outputs, strict=True), 1):
        result = _evaluate(ev, key, kind, v["inputs"], code)
        passed = None if result is None else _compare(kind, result, code, observable)[0]
        if result is None:
            outside.append(i)
        filled.append({**v, "observed": code, "notation_result": result, "passed": passed})

    msgs = []
    if count:
        msgs.append(f"{count} of {checked} cases differ from the real code")
    if checked == 0 and kind != "invariant" and not count:
        msgs.append(UNOBSERVABLE)
    if outside:
        msgs.append(f"vector(s) {outside} fall outside applies_when (not checked)")
    if applicable == 0:
        msgs.append("applies_when is false on every case: nothing was checked")
    passed = count == 0 and applicable > 0
    extras = {"cases_checked": checked, "cases_applicable": applicable, "mismatches": mismatches,
              "mismatch_count": count, "test_vectors": filled}
    return _gate(passed, msgs), extras


# ── public API ─────────────────────────────────────────────────────────────────────────


def check_card(card: Mapping[str, Any], ctx: EvidenceContext) -> dict[str, Any]:
    """Run E1–E7 on one draft. Returns {"passed", "gates", "cases_checked", "cases_applicable",
    "mismatches" (≤ 5, each {inputs, code_output, notation_output}), "mismatch_count",
    "test_vectors" (the agent's vectors with observed / notation_result / passed filled)}."""
    card = copy.deepcopy(dict(card))
    key = card_key(card)
    registry = {**ctx.registry, key: card}
    gates: dict[str, dict[str, Any]] = {}
    errs = validate_card(card)
    gates["E1"] = _gate(not errs, errs)
    gates["E2"] = _e2(card, ctx)
    gates["E3"] = _e3(card, ctx)
    gates["E4"] = _e4(card, ctx, registry)
    gates["E5"] = _e5(card, registry)
    gates["E6"] = _e6(card, ctx)
    unfilled = [{**v, "observed": None, "notation_result": None, "passed": None}
                for v in card.get("test_vectors") or []]
    extras: dict[str, Any] = {"cases_checked": 0, "cases_applicable": 0, "mismatches": [],
                              "mismatch_count": 0, "test_vectors": unfilled}
    blocked = [g for g in ("E4", "E5", "E6") if gates[g]["passed"] is not True]
    if blocked:
        gates["E7"] = _gate(None, [f"skipped: {', '.join(blocked)} failed"])
    else:
        gates["E7"], extras = _e7(card, key, ctx, registry)
    passed = all(gates[g]["passed"] is True for g in GATES)
    return {"passed": passed, "gates": gates, **extras}


def failed_gates(result: Mapping[str, Any]) -> list[str]:
    """Gates that ran and failed (skipped gates are not listed)."""
    return [g for g in GATES if result["gates"][g]["passed"] is False]


def apply_vectors(card: Mapping[str, Any], result: Mapping[str, Any]) -> dict[str, Any]:
    """The card with its test vectors' observed / notation_result / passed filled in."""
    out = copy.deepcopy(dict(card))
    out["test_vectors"] = copy.deepcopy(result["test_vectors"])
    return out


def check_dispositions(cards: Sequence[Mapping[str, Any]], dispositions: Sequence[Mapping[str, Any]],
                       facts: Mapping[str, Any], registry: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Exactly one disposition per candidate in the facts, with valid references and reasons."""
    known = [c["id"] for c in facts.get("candidates", [])]
    refs = {c.get("draft_ref") for c in cards if c.get("draft_ref")}
    counts: dict[str, int] = {}
    msgs: list[str] = []
    for d in dispositions:
        cid = d.get("candidate_id")
        counts[cid] = counts.get(cid, 0) + 1
        decision = d.get("decision")
        if cid not in known:
            msgs.append(f"{cid}: not a candidate in the facts")
        if decision == "rule":
            if d.get("card_ref") not in refs:
                msgs.append(f"{cid}: card_ref {d.get('card_ref')!r} is not a card in this extraction")
        elif decision == "covered_by_frozen":
            frozen = registry.get(d.get("frozen_id") or "")
            if not frozen or frozen.get("status") not in FROZEN:
                msgs.append(f"{cid}: frozen_id {d.get('frozen_id')!r} is not an approved card")
        elif decision == "not_a_rule":
            reason = d.get("reason") or ""
            dup = DUPLICATE_RE.match(reason)
            if dup:
                if dup.group(1) not in refs:
                    msgs.append(f"{cid}: duplicate_of {dup.group(1)!r} is not a card in this extraction")
            elif not NOT_A_RULE_RE.match(reason):
                msgs.append(f"{cid}: reason {reason!r} is not one of plumbing, presentation, io, "
                            "test_or_fixture, dead_code, duplicate_of:<ref>")
        else:
            msgs.append(f"{cid}: unknown decision {decision!r}")
    missing = [c for c in known if c not in counts]
    duplicates = sorted(c for c, n in counts.items() if n > 1)
    msgs = ([f"{c}: no disposition" for c in missing]
            + [f"{c}: {counts[c]} dispositions" for c in duplicates] + msgs)
    return {"passed": not msgs, "messages": msgs, "missing": missing, "duplicates": duplicates}


def check_extraction(cards: Sequence[Mapping[str, Any]], dispositions: Sequence[Mapping[str, Any]],
                     facts: Mapping[str, Any], ctx: EvidenceContext) -> dict[str, Any]:
    """check_card for every card (drafts may depend on each other) plus the disposition check."""
    registry = {**ctx.registry, **{card_key(c): dict(c) for c in cards}}
    cctx = EvidenceContext(facts=dict(facts), snapshot_root=ctx.snapshot_root, adapter_path=ctx.adapter_path,
                           meta=ctx.meta, registry=registry)
    results = {card_key(c): check_card(c, cctx) for c in cards}
    disp = check_dispositions(cards, dispositions, facts, registry)
    return {"passed": all(r["passed"] for r in results.values()) and disp["passed"],
            "cards": results, "dispositions": disp}


# ── CLI ────────────────────────────────────────────────────────────────────────────────


def gate_table(results: Mapping[str, Mapping[str, Any]]) -> str:
    mark = {True: "pass", False: "FAIL", None: "skip"}
    rows = ["card   " + "  ".join(f"{g:<4}" for g in GATES) + "  checked  mismatches"]
    for key, r in results.items():
        rows.append(f"{key:<6} " + "  ".join(f"{mark[r['gates'][g]['passed']]:<4}" for g in GATES)
                    + f"  {r['cases_checked']:>7}  {r['mismatch_count']:>10}")
        for g in GATES:
            for m in r["gates"][g]["messages"]:
                rows.append(f"         {g}: {m}")
    return "\n".join(rows)


def context_for(repo_key: str, path: str) -> EvidenceContext:
    """Facts, snapshot, adapter and approved Store cards for one file of a configured repo."""
    from scripts import store_manager
    from scripts.extract_code_facts import facts_for_file
    from scripts.harness import adapter_path, load_adapter_meta
    from scripts.snapshot_repo import repo_config, snapshot_dir

    cfg = repo_config(repo_key)
    root = snapshot_dir(repo_key, cfg["commit"])
    apath = adapter_path(cfg)
    try:
        registry = {c["id"]: c for c in store_manager.list_cards(repo_key)}
    except store_manager.StoreError:
        registry = {}
    return EvidenceContext(facts=facts_for_file(root, path), snapshot_root=root, adapter_path=apath,
                           meta=load_adapter_meta(apath), registry=registry)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.check_evidence",
                                     description="Run gates E1–E7 on draft cards against the real code.")
    parser.add_argument("--repo", required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--card", help="a JSON file with one draft card")
    group.add_argument("--extraction",
                       help="a JSON file with an extractor output (path, cards, dispositions)")
    args = parser.parse_args(argv)
    data = jsonio.load(args.card or args.extraction)
    if args.card:
        ctx = context_for(args.repo, data["source"]["path"])
        results = {card_key(data): check_card(data, ctx)}
        ok = results[card_key(data)]["passed"]
    else:
        ctx = context_for(args.repo, data["path"])
        res = check_extraction(data.get("cards", []), data.get("dispositions", []), ctx.facts, ctx)
        results, ok = res["cards"], res["passed"]
        print("dispositions: " + ("ok" if res["dispositions"]["passed"] else "PROBLEMS"))
        for m in res["dispositions"]["messages"]:
            print(f"  {m}")
    print(gate_table(results))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
