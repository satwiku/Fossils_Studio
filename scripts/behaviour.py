"""Card behaviour on a common input grid (DECISIONS D44, D48). Deterministic; no LLM.

Every card's notation is evaluated on one common set of inputs: the product of the adapter's
DOMAIN, or, when that grid is larger than MAX_COMMON_CASES, a fixed sample of it drawn with
random.Random(0). Two readings come from it:

- **facts** (D44): each card becomes a set of behaviour facts, and cards are compared by the
  Jaccard overlap of their fact sets.
- **agreement** (D44 refinement): two cards are compared only on the inputs where both apply and
  only on the outputs they share; the score is the share of those (input, output) cells where they
  give the same value, reported with the number of inputs compared.

`identity_matches` applies D48 step 2: a new draft keeps an existing card's ID when both sit at the
same path and symbol, produce the same output names, and agree on at least IDENTITY_THRESHOLD of
the cells they share.

This module never reads an answer key; `scripts/evaluate_run.py` feeds key rules to it as cards.
"""
from __future__ import annotations

import math
import random
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from scripts.notation import Evaluator, names_used

MAX_COMMON_CASES = 2000
IDENTITY_THRESHOLD = 0.99
SEED = 0


# ── the input grid ─────────────────────────────────────────────────────────────────────


def grid_info(meta: Mapping[str, Any]) -> dict[str, Any]:
    """How the common inputs are chosen: the full DOMAIN grid, or a seeded sample of it."""
    names = sorted(meta["INPUTS"])
    domain = meta.get("DOMAIN") or {}
    missing = [n for n in names if not domain.get(n)]
    if missing:
        raise ValueError(f"the adapter's DOMAIN gives no values for input(s) {missing}")
    size = math.prod(len(domain[n]) for n in names)
    if size <= MAX_COMMON_CASES:
        return {"grid": "full", "grid_size": size, "cases": size}
    return {"grid": "sample", "grid_size": size, "cases": MAX_COMMON_CASES, "seed": SEED}


def common_cases(meta: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The common inputs, in grid order (the last input name varies fastest). Above
    MAX_COMMON_CASES, a sample drawn with random.Random(0), without building the full grid."""
    info = grid_info(meta)
    names = sorted(meta["INPUTS"])
    values = [list(meta["DOMAIN"][n]) for n in names]
    if info["grid"] == "full":
        indices: Any = range(info["grid_size"])
    else:
        indices = sorted(random.Random(SEED).sample(range(info["grid_size"]), MAX_COMMON_CASES))
    cases = []
    for idx in indices:
        combo = []
        for vals in reversed(values):
            idx, r = divmod(idx, len(vals))
            combo.append(vals[r])
        cases.append(dict(zip(names, reversed(combo), strict=True)))
    return cases


# ── evaluating cards ───────────────────────────────────────────────────────────────────


def logic_outputs(card: Mapping[str, Any]) -> tuple[str, ...]:
    """The output names a card's logic produces ('holds' for an invariant)."""
    logic = card.get("logic") or {}
    if logic.get("kind") == "invariant":
        return ("holds",)
    if logic.get("kind") == "calculation":
        return tuple(sorted(logic.get("result") or {}))
    return tuple(sorted({k for r in logic.get("rules", []) for k in (r.get("then") or {})}))


def _probes(card: Mapping[str, Any], observed: list[Mapping[str, Any]],
            observable: list[str]) -> list[tuple[str, list[Any]]]:
    """For an invariant: each observable output it reads, with every value that output takes on
    the common cases plus one below and one above."""
    reads = sorted(set(observable) & names_used((card.get("logic") or {}).get("holds", "True")))
    out = []
    for o in reads:
        seen = sorted({obs[o] for obs in observed if isinstance(obs.get(o), (int, float))})
        out.append((o, sorted(set(seen) | ({seen[0] - 1, seen[-1] + 1} if seen else set()))))
    return out


def value_table(registry: Mapping[str, Mapping[str, Any]], ref: str, cases: list[dict[str, Any]],
                observed: list[Mapping[str, Any]], observable: list[str]) -> dict[tuple, dict[str, Any]]:
    """The card's results where it applies: {(case,): outputs} or, for an invariant,
    {(case, output, probe): {"holds": bool}}. Inputs where it doesn't apply or fails are absent."""
    ev = Evaluator(registry)
    card = registry[ref]
    table: dict[tuple, dict[str, Any]] = {}
    if (card.get("logic") or {}).get("kind") == "invariant":
        for o, probes in _probes(card, observed, observable):
            for i, (case, obs) in enumerate(zip(cases, observed, strict=True)):
                if "__error__" in obs:
                    continue
                for v in probes:
                    try:
                        r = ev.run(ref, case, {**obs, o: v})
                    except Exception:
                        continue
                    if r is not None:
                        table[(i, o, v)] = r
        return table
    for i, case in enumerate(cases):
        try:
            r = ev.run(ref, case)
        except Exception:
            continue
        if r is not None:
            table[(i,)] = r
    return table


def _canonical(values: list[Any]) -> list[Any]:
    """Relabel a category vector by order of first appearance (None stays None), so two
    classifications that split the inputs the same way compare equal whatever their labels."""
    labels: dict[str, int] = {}
    out = []
    for v in values:
        out.append(None if v is None else labels.setdefault(repr(v), len(labels)))
    return out


def facts_from_table(card: Mapping[str, Any], table: Mapping[tuple, Mapping[str, Any]], n_cases: int,
                     observable: list[str]) -> frozenset:
    """D44 facts:
    - an observable output o: (o, case, repr(value)) where the card applies;
    - any other output: ("~k", case, class) with classes relabelled by first appearance;
    - an invariant: ("holds:o", case, v) for each probe value v of an output o it reads, where it holds."""
    if (card.get("logic") or {}).get("kind") == "invariant":
        return frozenset((f"holds:{k[1]}", k[0], k[2]) for k, r in table.items() if r.get("holds"))
    results = [table.get((i,)) for i in range(n_cases)]
    names = sorted({k for r in results if r for k in r})
    hidden = [n for n in names if n not in observable]
    found: set[tuple] = set()
    for n in names:
        vals = [r.get(n) if r else None for r in results]
        if n in observable:
            found |= {(n, i, repr(v)) for i, v in enumerate(vals) if v is not None}
        else:
            tag = f"~{hidden.index(n)}"
            found |= {(tag, i, v) for i, v in enumerate(_canonical(vals)) if v is not None}
    return frozenset(found)


def agreement(ta: Mapping[tuple, Mapping[str, Any]], tb: Mapping[tuple, Mapping[str, Any]]) -> dict[str, Any]:
    """D44 refinement: compare two cards only where both apply and only on the outputs both give.
    score = equal cells ÷ compared cells (None when nothing can be compared); `cases` counts the
    distinct inputs compared."""
    both = sorted(set(ta) & set(tb))
    outputs = sorted(set().union(*(ta[k].keys() & tb[k].keys() for k in both))) if both else []
    cells = equal = 0
    cases: set[int] = set()
    for k in both:
        shared = ta[k].keys() & tb[k].keys()
        if shared:
            cases.add(k[0])
        for o in shared:
            cells += 1
            equal += ta[k][o] == tb[k][o]
    return {"agreement": round(equal / cells, 4) if cells else None, "cases": len(cases),
            "cells": cells, "outputs": outputs}


# ── pairing ────────────────────────────────────────────────────────────────────────────


def jaccard(a: frozenset, b: frozenset) -> float:
    return len(a & b) / len(a | b) if a | b else 1.0


def greedy_pairs(fa: Mapping[str, frozenset], fb: Mapping[str, frozenset]) -> dict[str, tuple[str, float]]:
    """D44: pair cards greedily by the highest Jaccard of their facts (ties: refs)."""
    pairs = sorted((-jaccard(a, b), ra, rb) for ra, a in fa.items() for rb, b in fb.items() if a & b)
    used_a: dict[str, tuple[str, float]] = {}
    used_b: set[str] = set()
    for neg, ra, rb in pairs:
        if ra not in used_a and rb not in used_b:
            used_a[ra] = (rb, round(-neg, 3))
            used_b.add(rb)
    return used_a


def agreement_pairs(ta: Mapping[str, Mapping[tuple, Any]], tb: Mapping[str, Mapping[tuple, Any]],
                    allowed: Callable[[str, str], bool] | None = None) -> dict[str, dict[str, Any]]:
    """Pair cards greedily by the refined agreement (ties: more inputs compared, then refs).
    Pairs with nothing to compare are never made. `allowed(a, b)` can restrict the candidates."""
    scored = []
    for ra in sorted(ta):
        for rb in sorted(tb):
            if allowed and not allowed(ra, rb):
                continue
            s = agreement(ta[ra], tb[rb])
            if s["agreement"] is not None:
                scored.append((-s["agreement"], -s["cases"], ra, rb, s))
    scored.sort(key=lambda x: x[:4])
    out: dict[str, dict[str, Any]] = {}
    used_b: set[str] = set()
    for _, _, ra, rb, s in scored:
        if ra not in out and rb not in used_b:
            out[ra] = {"to": rb, **s}
            used_b.add(rb)
    return out


def identity_compatible(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """D48 step 2 preconditions: same path, same symbol, same output names."""
    sa, sb = a.get("source") or {}, b.get("source") or {}
    return (sa.get("path") == sb.get("path") and sa.get("symbol") == sb.get("symbol")
            and logic_outputs(a) == logic_outputs(b))


def identity_matches(new: Mapping[str, Mapping[tuple, Any]], old: Mapping[str, Mapping[tuple, Any]],
                     new_cards: Mapping[str, Mapping[str, Any]],
                     old_cards: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """D48 step 2: {new_ref: {"to": old_id, "agreement", "cases", ...}} for every new card that
    agrees with a compatible old card on ≥ IDENTITY_THRESHOLD of the cells they share. Each old
    card is used at most once; the best agreements are taken first."""
    pairs = agreement_pairs(new, old, lambda a, b: identity_compatible(new_cards[a], old_cards[b]))
    return {a: p for a, p in pairs.items() if p["agreement"] >= IDENTITY_THRESHOLD}


# ── one repo's context ─────────────────────────────────────────────────────────────────


class BehaviourContext:
    """Common cases, and the real code's outputs on them (needed for invariants), for one repo.

    The real code runs only through the harness (adapter subprocess; CLAUDE.md rule 7)."""

    def __init__(self, adapter: str | Path, snapshot_root: str | Path) -> None:
        from scripts.harness import load_adapter_meta, run_cases

        self.meta = load_adapter_meta(adapter)
        self.grid = grid_info(self.meta)
        self.cases = common_cases(self.meta)
        self.observed = run_cases(adapter, snapshot_root, self.cases)
        self.observable = sorted(self.meta["OUTPUTS"])

    @classmethod
    def for_repo(cls, cfg: Mapping[str, Any], commit: str) -> BehaviourContext:
        from scripts.harness import adapter_path
        from scripts.snapshot_repo import snapshot_dir

        return cls(adapter_path(cfg), snapshot_dir(cfg["key"], commit))

    def tables(self, registry: Mapping[str, Mapping[str, Any]], refs: list[str]) -> dict[str, dict]:
        return {r: value_table(registry, r, self.cases, self.observed, self.observable) for r in refs}

    def facts(self, registry: Mapping[str, Mapping[str, Any]], refs: list[str],
              tables: Mapping[str, Mapping[tuple, Any]] | None = None) -> dict[str, frozenset]:
        tables = tables or self.tables(registry, refs)
        return {r: facts_from_table(registry[r], tables[r], len(self.cases), self.observable) for r in refs}
