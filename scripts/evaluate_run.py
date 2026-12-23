"""Evaluation of one run, and stability between two runs (ARCHITECTURE §13).

Only this script, `scripts/decision_tests.py` and `tests/` read `answer-keys/` (rule 5, D68). What it writes
(`runs/<id>/metrics.json`, `compare-<run>.json`) contains answer-key names and must never be given
to an agent: no prompt, skill, agent file or fixture is built from a run's evaluation files.

Matching (BUILD_PLAN M5): a card matches a key rule when they share a path and the card's
`source.lines` include ≥ 1 of the rule's `anchor_lines` ("span"). Two stricter readings are
reported next to it (DECISIONS D43): "candidates" uses only the lines of the card's
`covers_candidates`; "one_to_one" pairs each card with at most one key rule and each key rule with
at most one card, greedily by the highest Jaccard overlap of candidate lines and anchor lines
(ties: card ref, then key), so a card spanning a whole method can't count for every rule.

Behaviour (DECISIONS D44): every card's notation, and every answer-key rule's logic, is evaluated
on one common input set (the product of the adapter's DOMAIN; sampled with random.Random(0) above
2,000 cases). Each card becomes a set of behaviour facts; cards (and key rules) are compared by the
Jaccard overlap of their fact sets, wherever in the file they sit and however their outputs are named.

    python -m scripts.evaluate_run --repo GR --run GR-run-001
    python -m scripts.evaluate_run --repo GR --compare GR-run-002 GR-run-003
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from scripts import jsonio, settings
from scripts import store_manager as sm
from scripts.behaviour import (
    IDENTITY_THRESHOLD,
    BehaviourContext,
    agreement,
    agreement_pairs,
    greedy_pairs,
    identity_matches,
)
from scripts.behaviour import jaccard as fact_jaccard

MATCH_MODES = ("span", "candidates")
DECIDING_ACTIONS = ("approve", "approve_with_edits", "reject")


# ── inputs ─────────────────────────────────────────────────────────────────────────────


def load_answer_key(cfg: Mapping[str, Any]) -> dict[str, Any] | None:
    """The answer key named in the repo config, or None. Only this module reads answer keys."""
    rel = cfg.get("answer_key")
    if not rel:
        return None
    p = Path(rel) if Path(rel).is_absolute() else settings.REPO_ROOT / rel
    return yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else None


def _parse_time(ts: str | None) -> datetime | None:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) if ts else None


def _cand_line(candidate_id: str) -> int:
    return int(candidate_id.rsplit(":", 1)[1])


def _summary(card: Mapping[str, Any], ref: str, binding_key: str | None, status: str) -> dict[str, Any]:
    src = card.get("source") or {}
    lines = src.get("lines") or {}
    return {"ref": ref, "name": card.get("name"), "type": card.get("type"), "path": src.get("path"),
            "symbol": src.get("symbol"), "start": lines.get("start"), "end": lines.get("end"),
            "covers_candidates": sorted(card.get("covers_candidates", []), key=_cand_line),
            "binding_key": binding_key, "status": status}


def run_cards(run: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The cards a run produced. Normal runs: the Store cards it saved, with the binding key and
    status recorded for this run in their history. Stability runs: `runs/<id>/cards/`."""
    out = []
    if run["mode"] == "stability":
        base = sm.run_dir(run["run_id"]) / "cards"
        for p in sorted(base.rglob("*.json")) if base.exists() else []:
            card = jsonio.load(p)
            out.append(_summary(card, card.get("id") or card.get("draft_ref"), card.get("binding_key"),
                                card.get("status")))
        return sorted(out, key=lambda c: (c["path"] or "", c["start"] or 0, c["ref"]))
    for f in run.get("files", {}).values():
        for cid in sorted(f.get("card_ids") or {}):
            card = sm.get_card(cid)
            events = [h for h in card.get("history", []) if h.get("event") == "drafted"
                      and h.get("run_id") == run["run_id"]]
            ev = events[-1] if events else {}
            out.append(_summary(card, cid, ev.get("binding_key", card.get("binding_key")),
                                ev.get("status", card.get("status"))))
    return sorted(out, key=lambda c: (c["path"] or "", c["start"] or 0, c["ref"]))


def llm_requests(run_id: str) -> dict[str, Any]:
    """Accepted LLM calls and all requests sent, rejected handoff requests included (DECISIONS D40).
    Logs written before D40 have no `requests` field; for a handoff run the count is then read
    from `<HANDOFF_DIR>/<run_id>/handoff.json` when it still exists."""
    llm_dir = sm.run_dir(run_id) / "llm"
    logs = [jsonio.load(p) for p in sorted(llm_dir.glob("*.json"))] if llm_dir.exists() else []
    index_path = Path(settings.HANDOFF_DIR) / run_id / "handoff.json"
    index = jsonio.load(index_path) if index_path.exists() else None
    total, source = 0, "llm logs"
    for log in logs:
        if "requests" in log:
            total += int(log["requests"])
        elif log.get("provider") == "handoff" and index is not None:
            total += sum(1 for r in index["requests"] if r["key"] == log["key"])
            source = "llm logs + handoff.json"
        else:
            total += 1
    rejected = [r["request"] for r in index["requests"] if r["state"] == "rejected"] if index else []
    return {"llm_calls": len(logs), "llm_requests": total, "rejected_requests": rejected,
            "requests_source": source,
            "input_tokens": _sum(log.get("input_tokens") for log in logs),
            "output_tokens": _sum(log.get("output_tokens") for log in logs),
            "llm_latency_s": round(sum(float(log.get("latency_s") or 0) for log in logs), 3),
            "providers": sorted({log.get("provider") for log in logs if log.get("provider")})}


def _sum(values: Any) -> int | None:
    nums = [v for v in values if isinstance(v, int)]
    return sum(nums) if nums else None


# ── metrics ────────────────────────────────────────────────────────────────────────────


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def evidence_rates(run: Mapping[str, Any]) -> dict[str, Any]:
    """First try: cards passing all gates in attempt 1 ÷ cards in attempt 1, over the files that
    called the agent. After retry: the final cards. Attempt 1 results come from
    `checks/<path>.attempt1.json`; for a file decided on its first attempt they equal the final ones."""
    first_pass = first_total = final_pass = final_total = 0
    unknown: list[str] = []
    for path, f in sorted(run.get("files", {}).items()):
        if not f.get("agent"):
            continue
        final_total += f["cards"] + len(f.get("unsaved", []))
        final_pass += f["in_review"]
        art = sm.run_dir(run["run_id"]) / "checks" / f"{path}.attempt1.json"
        if art.exists():
            chk = jsonio.load(art)
            first_total += len(chk["cards"])
            first_pass += sum(1 for c in chk["cards"].values() if c["passed"])
        elif f["attempts"] == 1:
            first_total += f["cards"] + len(f.get("unsaved", []))
            first_pass += f["in_review"]
        else:
            unknown.append(path)
    return {"first_try": None if unknown else _rate(first_pass, first_total),
            "first_try_counts": [first_pass, first_total], "after_retry": _rate(final_pass, final_total),
            "after_retry_counts": [final_pass, final_total], "first_try_unknown_for": unknown}


def _card_lines(card: Mapping[str, Any], mode: str) -> set[int]:
    if mode == "candidates":
        return {_cand_line(c) for c in card["covers_candidates"]}
    if card["start"] is None or card["end"] is None:
        return set()
    return set(range(card["start"], card["end"] + 1))


def answer_key_scores(cards: list[dict[str, Any]], key: Mapping[str, Any], mode: str) -> dict[str, Any]:
    rules = key.get("rules", [])
    matches: dict[str, list[str]] = {}
    for c in cards:
        lines = _card_lines(c, mode)
        matches[c["ref"]] = [r["key"] for r in rules
                             if r["path"] == c["path"] and lines & set(r["anchor_lines"])]
    by_rule = {r["key"]: [c for c, ks in matches.items() if r["key"] in ks] for r in rules}
    matched_rules = [k for k, cs in by_rule.items() if cs]
    matching_cards = [c for c, ks in matches.items() if ks]
    not_rules_only = []
    for c in cards:
        if matches[c["ref"]]:
            continue
        lines = _card_lines(c, mode)
        hits = [nr for nr in key.get("not_rules", []) if nr["path"] == c["path"]
                and lines & set(range(nr["lines"][0], nr["lines"][1] + 1))]
        if hits:
            not_rules_only.append({"card": c["ref"], "not_rules": [nr["why"] for nr in hits]})
    names = {r["key"]: r["name"] for r in rules}
    return {
        "recall": _rate(len(matched_rules), len(rules)),
        "recall_counts": [len(matched_rules), len(rules)],
        "precision": _rate(len(matching_cards), len(cards)),
        "precision_counts": [len(matching_cards), len(cards)],
        "unmatched_key_rules": [{"key": k, "name": names[k]} for k, cs in by_rule.items() if not cs],
        "cards_without_key_rule": [c for c, ks in matches.items() if not ks],
        "cards_touching_only_not_rules": not_rules_only,
        "too_coarse": {c: ks for c, ks in matches.items() if len(ks) > 1},
        "too_fine": {k: cs for k, cs in by_rule.items() if len(cs) > 2},
        "matches": matches,
    }


def jaccard(a: set[int], b: set[int]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def one_to_one(cards: list[dict[str, Any]], key: Mapping[str, Any]) -> dict[str, Any]:
    rules = key.get("rules", [])
    pairs = []
    for c in cards:
        lines = _card_lines(c, "candidates")
        for r in rules:
            j = jaccard(lines, set(r["anchor_lines"])) if r["path"] == c["path"] else 0.0
            if j > 0:
                pairs.append((-j, c["ref"], r["key"]))
    pairs.sort()
    used_c: dict[str, tuple[str, float]] = {}
    used_k: set[str] = set()
    for neg, cref, k in pairs:
        if cref not in used_c and k not in used_k:
            used_c[cref] = (k, round(-neg, 3))
            used_k.add(k)
    names = {r["key"]: r["name"] for r in rules}
    return {"recall": _rate(len(used_k), len(rules)), "recall_counts": [len(used_k), len(rules)],
            "precision": _rate(len(used_c), len(cards)), "precision_counts": [len(used_c), len(cards)],
            "pairs": {c: {"key": k, "jaccard": j} for c, (k, j) in sorted(used_c.items())},
            "unmatched_key_rules": [{"key": r["key"], "name": names[r["key"]]} for r in rules
                                    if r["key"] not in used_k],
            "unpaired_cards": sorted(c["ref"] for c in cards if c["ref"] not in used_c)}


# ── behaviour (D44, D48) ───────────────────────────────────────────────────────────────


def run_card_registry(run: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Full cards of a run keyed by the name `depends_on` uses (Store ID, or draft_ref in a
    stability run); Store cards fill in dependencies outside the run."""
    if run["mode"] == "stability":
        base = sm.run_dir(run["run_id"]) / "cards"
        cards = [jsonio.load(p) for p in sorted(base.rglob("*.json"))] if base.exists() else []
    else:
        cards = [sm.get_card(cid) for f in run.get("files", {}).values()
                 for cid in sorted(f.get("card_ids") or {})]
    reg = {c.get("id") or c["draft_ref"]: c for c in cards}
    for c in cards:
        for dep in c.get("depends_on", []):
            if dep not in reg and sm.CARD_ID_RE.match(dep):
                try:
                    reg[dep] = sm.get_card(dep)
                except sm.StoreError:
                    pass
    return reg


def _run_refs(run: Mapping[str, Any], reg: Mapping[str, Any]) -> list[str]:
    return sorted(r for r in reg if r in {c["ref"] for c in run_cards(run)})


def _refined(pairs: Mapping[str, Mapping[str, Any]], key_name: str) -> list[dict[str, Any]]:
    return [{"a": a, key_name: p["to"], "agreement": p["agreement"], "cases": p["cases"],
             "outputs": p["outputs"]} for a, p in sorted(pairs.items())]


def behaviour_vs_key(run: Mapping[str, Any], key: Mapping[str, Any],
                     bctx: BehaviourContext) -> dict[str, Any]:
    reg = run_card_registry(run)
    refs = _run_refs(run, reg)
    card_tables = bctx.tables(reg, refs)
    card_facts = bctx.facts(reg, refs, card_tables)
    rules = {r["key"]: {"logic": r["logic"], "depends_on": r.get("depends_on") or []}
             for r in key.get("rules", [])}
    key_tables = bctx.tables(rules, sorted(rules))
    key_facts = bctx.facts(rules, sorted(rules), key_tables)
    pairs = greedy_pairs(card_facts, key_facts)
    best = {c: max(((fact_jaccard(f, kf), k) for k, kf in key_facts.items()), default=(0.0, None))
            for c, f in card_facts.items()}
    names = {r["key"]: r["name"] for r in key.get("rules", [])}
    paired_keys = {k for k, _ in pairs.values()}
    return {"cases": len(bctx.cases), "grid": bctx.grid,
            "recall": _rate(len(paired_keys), len(rules)), "recall_counts": [len(paired_keys), len(rules)],
            "precision": _rate(len(pairs), len(refs)), "precision_counts": [len(pairs), len(refs)],
            "pairs": {c: {"key": k, "jaccard": j} for c, (k, j) in sorted(pairs.items())},
            "best_key": {c: {"key": k, "jaccard": round(j, 3)} for c, (j, k) in sorted(best.items())},
            "refined_pairs": _refined(agreement_pairs(card_tables, key_tables), "key"),
            "unmatched_key_rules": [{"key": k, "name": names[k]} for k in sorted(rules)
                                    if k not in paired_keys]}


def behaviour_compare(ra: Mapping[str, Any], rb: Mapping[str, Any], bctx: BehaviourContext) -> dict[str, Any]:
    out: dict[str, Any] = {"cases": len(bctx.cases), "grid": bctx.grid}
    facts, tables, regs = {}, {}, {}
    for name, run in (("a", ra), ("b", rb)):
        regs[name] = reg = run_card_registry(run)
        refs = _run_refs(run, reg)
        tables[name] = bctx.tables(reg, refs)
        facts[name] = bctx.facts(reg, refs, tables[name])
    fa, fb = facts["a"], facts["b"]
    pairs = greedy_pairs(fa, fb)
    equal = sum(1 for _, j in pairs.values() if j == 1.0)
    union = len(fa) + len(fb) - equal
    refined = agreement_pairs(tables["a"], tables["b"])
    out.update({
        "stability": _rate(equal, union) if union else 1.0, "stability_counts": [equal, union],
        "pairs": [{"a": a, "b": b, "jaccard": j} for a, (b, j) in sorted(pairs.items())],
        "unpaired_a": sorted(set(fa) - set(pairs)),
        "unpaired_b": sorted(set(fb) - {b for b, _ in pairs.values()}),
        "refined_pairs": _refined(refined, "b"),
        "refined_counts": {"pairs": len(refined),
                           "agreement_1": sum(p["agreement"] == 1.0 for p in refined.values()),
                           "agreement_at_least_threshold": sum(p["agreement"] >= IDENTITY_THRESHOLD
                                                               for p in refined.values()),
                           "threshold": IDENTITY_THRESHOLD},
    })
    # what each run as a whole predicts for each observable output on the common cases
    agreement_by_output = {}
    for o in bctx.observable:
        pa = {(i, v) for f in fa.values() for (n, i, v) in f if n == o}
        pb = {(i, v) for f in fb.values() for (n, i, v) in f if n == o}
        ca, cb = {i for i, _ in pa}, {i for i, _ in pb}
        conflicts = (len(pa) - len(ca)) + (len(pb) - len(cb))  # a case predicted two ways inside one run
        agreement_by_output[o] = {"cases_predicted": [len(ca), len(cb)], "same_value": len(pa & pb),
                                  "rate": _rate(len(pa & pb), len(ca | cb)),
                                  "conflicts_inside_a_run": conflicts}
    out["prediction_agreement"] = agreement_by_output
    out["identity_d48"] = identity_d48(ra, rb, regs["a"], regs["b"], tables["a"], tables["b"])
    return out


def identity_d48(ra: Mapping[str, Any], rb: Mapping[str, Any], reg_a: Mapping[str, Any],
                 reg_b: Mapping[str, Any], ta: Mapping[str, Any], tb: Mapping[str, Any]) -> dict[str, Any]:
    """What D48 would do if run B's drafts were saved over run A's cards: step 1 same binding
    key, step 2 same path/symbol/outputs and agreement ≥ the threshold, step 3 a new card."""
    ca, cb = {c["ref"]: c for c in run_cards(ra)}, {c["ref"]: c for c in run_cards(rb)}
    by_key: dict[str, list[str]] = {}
    for ref in sorted(ca):
        by_key.setdefault(ca[ref]["binding_key"], []).append(ref)
    matches: list[dict[str, Any]] = []
    claimed: set[str] = set()
    for ref in sorted(cb):
        free = [a for a in by_key.get(cb[ref]["binding_key"], []) if a not in claimed]
        if free:
            claimed.add(free[0])
            matches.append({"b": ref, "a": free[0], "by": "binding_key"})
    rest_b = sorted(set(cb) - {m["b"] for m in matches})
    rest_a = sorted(set(ca) - claimed)
    beh = identity_matches({r: tb.get(r, {}) for r in rest_b}, {r: ta.get(r, {}) for r in rest_a},
                           {r: reg_b[r] for r in rest_b}, {r: reg_a[r] for r in rest_a})
    for ref, p in sorted(beh.items()):
        matches.append({"b": ref, "a": p["to"], "by": "behaviour", "agreement": p["agreement"],
                        "cases": p["cases"]})
    matched_b = {m["b"] for m in matches}
    matched_a = {m["a"] for m in matches}
    n_bk = sum(m["by"] == "binding_key" for m in matches)
    return {"threshold": IDENTITY_THRESHOLD, "cards_b": len(cb),
            "by_binding_key": n_bk, "by_behaviour": len(matches) - n_bk, "new": len(cb) - len(matches),
            "ids_kept": _rate(len(matches), len(cb)) if cb else 1.0,
            "matches": sorted(matches, key=lambda m: m["b"]),
            "new_cards": sorted(set(cb) - matched_b), "not_carried_over": sorted(set(ca) - matched_a)}


# ── split and merge lineage (D50; measurement only, not wired into the Store) ──────────


def _closure(reg: Mapping[str, Mapping[str, Any]], ref: str, refs: set[str]) -> set[str]:
    """The card and every card of the same run it depends on, directly or not."""
    out: set[str] = set()
    todo = [ref]
    while todo:
        x = todo.pop()
        if x not in out:
            out.add(x)
            todo += [d for d in reg[x].get("depends_on", []) if d in refs]
    return out


def _reproduces(tx: Mapping[tuple, Any], ty: Mapping[tuple, Any]) -> dict[str, Any] | None:
    """Card x reproduces card y: they apply on the same inputs and agree on all of them (1.0)."""
    if not ty or set(tx) != set(ty):
        return None
    s = agreement(tx, ty)
    return s if s["agreement"] == 1.0 else None


def _groups(reg_x: Mapping[str, Any], tx: Mapping[str, Mapping[tuple, Any]],
            ty: Mapping[str, Mapping[tuple, Any]]) -> dict[str, dict[str, Any]]:
    """For each card y: the smallest group of run X (a card x with its dependency closure) whose
    card x reproduces y (ties: card ref)."""
    refs_x = set(tx)
    found: dict[str, dict[str, Any]] = {}
    for y in sorted(ty):
        best = None
        for x in sorted(tx):
            s = _reproduces(tx[x], ty[y])
            if s:
                group = _closure(reg_x, x, refs_x)
                if best is None or len(group) < len(best["group"]):
                    best = {"card": x, "group": sorted(group), "cases": s["cases"]}
        if best:
            found[y] = best
    return found


def lineage_from_tables(reg_a: Mapping[str, Mapping[str, Any]], ta: Mapping[str, Mapping[tuple, Any]],
                        reg_b: Mapping[str, Mapping[str, Any]], tb: Mapping[str, Mapping[tuple, Any]]
                        ) -> dict[str, Any]:
    """D50 measurement between two sets of cards (value tables from scripts/behaviour.py).

    - `b_from_a` / `a_from_b`: for each card, the group of the other run that reproduces it.
    - A card is *accounted for* when some card of the other run reproduces it one to one.
    - `merges`: a card of B reproduced by a group of A that holds cards of A nothing in B
      reproduces (`absorbed`): B merged them into one card. `splits`: the same seen from A.
    - `unexplained_a` / `unexplained_b`: cards neither reproduced nor absorbed."""
    b_from_a, a_from_b = _groups(reg_a, ta, tb), _groups(reg_b, tb, ta)
    accounted_a, accounted_b = set(a_from_b), set(b_from_a)
    merges, splits = [], []
    absorbed_a: set[str] = set()
    absorbed_b: set[str] = set()
    for y, g in sorted(b_from_a.items()):
        extra = sorted(set(g["group"]) - accounted_a)
        if extra:
            absorbed_a |= set(extra)
            merges.append({"into_b": y, "from_a": [g["card"], *extra], "cases": g["cases"]})
    for x, g in sorted(a_from_b.items()):
        extra = sorted(set(g["group"]) - accounted_b)
        if extra:
            absorbed_b |= set(extra)
            splits.append({"a": x, "into_b": [g["card"], *extra], "cases": g["cases"]})
    return {"b_from_a": b_from_a, "a_from_b": a_from_b, "merges": merges, "splits": splits,
            "unexplained_a": sorted(set(ta) - accounted_a - absorbed_a),
            "unexplained_b": sorted(set(tb) - accounted_b - absorbed_b)}


def lineage(run_a: str, run_b: str, cfg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """D50 measurement for two runs of one repo on one commit: which cards of one run, together
    with the cards they depend on, reproduce a card of the other (agreement 1.0 on the inputs
    where it applies). Reports only; nothing is written."""
    ra, rb = sm.get_run(run_a), sm.get_run(run_b)
    if ra["commit"] != rb["commit"]:
        raise sm.StoreError(f"{run_a} and {run_b} are on different commits")
    if cfg is None:
        from scripts.snapshot_repo import repo_config
        cfg = repo_config(ra["repo_key"])
    bctx = BehaviourContext.for_repo(cfg, ra["commit"])
    reg_a, reg_b = run_card_registry(ra), run_card_registry(rb)
    ta = bctx.tables(reg_a, _run_refs(ra, reg_a))
    tb = bctx.tables(reg_b, _run_refs(rb, reg_b))
    return {"run_a": run_a, "run_b": run_b, "cases": len(bctx.cases),
            **lineage_from_tables(reg_a, ta, reg_b, tb)}


def sme_correction(repo_key: str, card_ids: list[str]) -> dict[str, Any]:
    """(edited + rejected) ÷ reviewed, from each card's latest SME decision."""
    latest: dict[str, str] = {}
    ids = set(card_ids)
    for ev in sm.load_reviews(repo_key):
        if ev.get("card_id") in ids and ev.get("action") in DECIDING_ACTIONS:
            latest[ev["card_id"]] = ev["action"]
    counts = Counter(latest.values())
    corrected = counts["approve_with_edits"] + counts["reject"]
    return {"rate": _rate(corrected, len(latest)), "reviewed": len(latest), "approved": counts["approve"],
            "edited": counts["approve_with_edits"], "rejected": counts["reject"]}


def evaluate(repo_key: str, run_id: str, answer_key: Mapping[str, Any] | None = None,
             cfg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Metrics for one run (BUILD_PLAN M5). `answer_key` defaults to the one in the repo config."""
    run = sm.get_run(run_id)
    if run["repo_key"] != repo_key:
        raise sm.StoreError(f"{run_id} belongs to {run['repo_key']}, not {repo_key}")
    if cfg is None:
        from scripts.snapshot_repo import repo_config
        cfg = repo_config(repo_key)
    if answer_key is None:
        answer_key = load_answer_key(cfg)
    files = run.get("files", {})
    total = sum(f["candidates"] for f in files.values())
    covered = sum(f["covered"] for f in files.values())
    cards = run_cards(run)
    started, finished = _parse_time(run.get("started_at")), _parse_time(run.get("finished_at"))
    end = finished or datetime.now(UTC).replace(microsecond=0)
    metrics: dict[str, Any] = {
        "run_id": run_id, "repo_key": repo_key, "mode": run["mode"], "status": run["status"],
        "commit": run.get("commit"), "evaluated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "coverage": {"rate": _rate(covered, total) if total else 1.0, "covered": covered, "candidates": total,
                     "settled_in_code": sum(f.get("settled", 0) for f in files.values()),
                     "missing": sorted(c for f in files.values() for c in f.get("missing", []))},
        "evidence": evidence_rates(run),
        "cards": {"total": len(cards), "by_type": dict(sorted(Counter(c["type"] for c in cards).items())),
                  "by_status": dict(sorted(Counter(c["status"] for c in cards).items())),
                  "list": [{k: c[k] for k in ("ref", "name", "type", "start", "end", "binding_key")}
                           for c in cards]},
        "llm": llm_requests(run_id),
        "time": {"wall_s": int((end - started).total_seconds()) if started else None,
                 "note": "wall time includes waiting for handoff answers" if run.get("resumed_at") else None},
        "sme": sme_correction(repo_key, [c["ref"] for c in cards]) if run["mode"] == "normal" else None,
        "answer_key": None,
        "caveats": [cfg["evaluation_note"]] if cfg.get("evaluation_note") else [],
    }
    if answer_key:
        metrics["answer_key"] = {"rules": len(answer_key.get("rules", [])),
                                 **{m: answer_key_scores(cards, answer_key, m) for m in MATCH_MODES},
                                 "one_to_one": one_to_one(cards, answer_key)}
        try:
            bctx = BehaviourContext.for_repo(cfg, run["commit"])
            metrics["answer_key"]["behaviour"] = behaviour_vs_key(run, answer_key, bctx)
        except Exception as e:  # no snapshot or adapter: report, don't fail the evaluation
            metrics["answer_key"]["behaviour"] = {"error": f"{type(e).__name__}: {e}"}
    return metrics


# ── stability ──────────────────────────────────────────────────────────────────────────


def compare(run_a: str, run_b: str, cfg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Stability = cards with equal binding_key and type ÷ union of binding keys, plus the
    differences. Also reported: the same over (path, symbol, covered candidates), which ignores
    small changes to a card's line span."""
    ra, rb = sm.get_run(run_a), sm.get_run(run_b)
    ca, cb = run_cards(ra), run_cards(rb)
    ka = {c["binding_key"]: c for c in ca}
    kb = {c["binding_key"]: c for c in cb}
    union = sorted(set(ka) | set(kb))
    same = [k for k in union if k in ka and k in kb and ka[k]["type"] == kb[k]["type"]]

    def brief(c: Mapping[str, Any]) -> dict[str, Any]:
        return {k: c[k] for k in ("ref", "name", "type", "start", "end", "binding_key")}

    def cand_key(c: Mapping[str, Any]) -> tuple:
        return (c["path"], c["symbol"], tuple(c["covers_candidates"]), c["type"])

    sa, sb = {cand_key(c) for c in ca}, {cand_key(c) for c in cb}
    try:
        if cfg is None:
            from scripts.snapshot_repo import repo_config
            cfg = repo_config(ra["repo_key"])
        if ra["commit"] == rb["commit"]:
            behaviour = behaviour_compare(ra, rb, BehaviourContext.for_repo(cfg, ra["commit"]))
        else:
            behaviour = {"error": "runs are on different commits"}
    except Exception as e:
        behaviour = {"error": f"{type(e).__name__}: {e}"}
    return {
        "behaviour": behaviour,
        "run_a": run_a, "run_b": run_b, "cards_a": len(ca), "cards_b": len(cb),
        "stability": _rate(len(same), len(union)) if union else 1.0,
        "stability_counts": [len(same), len(union)],
        "candidate_set_stability": _rate(len(sa & sb), len(sa | sb)) if sa | sb else 1.0,
        "only_in_a": [brief(ka[k]) for k in union if k not in kb],
        "only_in_b": [brief(kb[k]) for k in union if k not in ka],
        "type_changed": [{"binding_key": k, "a": ka[k]["type"], "b": kb[k]["type"]}
                         for k in union if k in ka and k in kb and ka[k]["type"] != kb[k]["type"]],
    }


# ── report ─────────────────────────────────────────────────────────────────────────────


def _pct(v: float | None) -> str:
    return "—" if v is None else f"{100 * v:.1f}%"


def render(m: Mapping[str, Any]) -> str:
    ev, llm, cov = m["evidence"], m["llm"], m["coverage"]
    rows = [f"Metrics for {m['run_id']} ({m['mode']}, {m['status']})", "",
            f"{'Metric':<34}{'Value':<12}Detail",
            f"{'Coverage':<34}{_pct(cov['rate']):<12}{cov['covered']}/{cov['candidates']} candidates "
            f"({cov['settled_in_code']} settled in code)",
            f"{'Evidence pass, first try':<34}{_pct(ev['first_try']):<12}{ev['first_try_counts'][0]}/"
            f"{ev['first_try_counts'][1]} cards",
            f"{'Evidence pass, after retry':<34}{_pct(ev['after_retry']):<12}{ev['after_retry_counts'][0]}/"
            f"{ev['after_retry_counts'][1]} cards"]
    ak = m.get("answer_key")
    if ak:
        for mode in MATCH_MODES:
            s = ak[mode]
            label = "by source.lines" if mode == "span" else "by covered candidates"
            rows += [f"{'Recall (' + label + ')':<34}{_pct(s['recall']):<12}{s['recall_counts'][0]}/"
                     f"{s['recall_counts'][1]} key rules",
                     f"{'Precision (' + label + ')':<34}{_pct(s['precision']):<12}{s['precision_counts'][0]}/"
                     f"{s['precision_counts'][1]} cards",
                     f"{'Too coarse (' + label + ')':<34}{len(s['too_coarse']):<12}"
                     "cards matching > 1 key rule",
                     f"{'Too fine (' + label + ')':<34}{len(s['too_fine']):<12}key rules over > 2 cards"]
        b = ak.get("behaviour") or {}
        if "error" not in b:
            rows += [f"{'Recall (behaviour)':<34}{_pct(b['recall']):<12}{b['recall_counts'][0]}/"
                     f"{b['recall_counts'][1]} key rules ({b['cases']} common inputs)",
                     f"{'Precision (behaviour)':<34}{_pct(b['precision']):<12}{b['precision_counts'][0]}/"
                     f"{b['precision_counts'][1]} cards"]
        o = ak["one_to_one"]
        rows += [f"{'Recall (one-to-one)':<34}{_pct(o['recall']):<12}{o['recall_counts'][0]}/"
                 f"{o['recall_counts'][1]} key rules",
                 f"{'Precision (one-to-one)':<34}{_pct(o['precision']):<12}{o['precision_counts'][0]}/"
                 f"{o['precision_counts'][1]} cards"]
    else:
        rows.append(f"{'Recall / precision':<34}{'—':<12}no answer key")
    sme = m.get("sme")
    rows += [f"{'SME correction rate':<34}{_pct(sme['rate']) if sme else '—':<12}"
             f"{sme['reviewed'] if sme else 0} reviewed",
             f"{'LLM requests (accepted calls)':<34}{llm['llm_requests']:<12}{llm['llm_calls']} accepted; "
             f"rejected: {', '.join(llm['rejected_requests']) or 'none'}",
             f"{'Tokens in / out':<34}{str(llm['input_tokens']) + ' / ' + str(llm['output_tokens']):<12}"
             f"{'handoff answers report no tokens' if 'handoff' in llm['providers'] else ''}",
             f"{'Wall time':<34}{str(m['time']['wall_s']) + ' s':<12}{m['time']['note'] or ''}",
             "", "Cards by type: " + ", ".join(f"{t} {n}" for t, n in m["cards"]["by_type"].items())]
    if ak:
        rows.append("")
        rows.append(f"{'Card':<9}{'behaviour pair':<20}{'one-to-one pair':<20}{'by candidates':<24}"
                    "by source.lines")
        o = ak["one_to_one"]
        bp = (ak.get("behaviour") or {}).get("pairs", {})
        for c in sorted(ak["span"]["matches"]):
            pair = o["pairs"].get(c)
            one = f"{pair['key']} ({pair['jaccard']:.3f})" if pair else "-"
            beh = f"{bp[c]['key']} ({bp[c]['jaccard']:.3f})" if c in bp else "-"
            rows.append(f"{c:<9}{beh:<20}{one:<20}{','.join(ak['candidates']['matches'][c]) or '-':<24}"
                        f"{len(ak['span']['matches'][c])} key rules")
        if o["unmatched_key_rules"]:
            rows.append("Unmatched key rules (one-to-one): "
                        + "; ".join(f"{r['key']} {r['name']}" for r in o["unmatched_key_rules"]))
        for mode in MATCH_MODES:
            s = ak[mode]
            if s["unmatched_key_rules"]:
                rows.append(f"Unmatched key rules ({mode}): "
                            + "; ".join(f"{r['key']} {r['name']}" for r in s["unmatched_key_rules"]))
            if s["cards_touching_only_not_rules"]:
                rows.append(f"Cards touching only not_rules lines ({mode}): "
                            + ", ".join(x["card"] for x in s["cards_touching_only_not_rules"]))
    for note in m.get("caveats", []):
        rows += ["", f"Caveat: {note}"]
    return "\n".join(rows)


def render_compare(c: Mapping[str, Any]) -> str:
    rows = [f"Stability {c['run_a']} vs {c['run_b']}: {_pct(c['stability'])} "
            f"({c['stability_counts'][0]}/{c['stability_counts'][1]} binding keys with the same type); "
            f"by covered candidates: {_pct(c['candidate_set_stability'])}",
            f"cards: {c['cards_a']} vs {c['cards_b']}"]
    for label, key in (("only in " + c["run_a"], "only_in_a"), ("only in " + c["run_b"], "only_in_b")):
        for x in c[key]:
            rows.append(f"  {label}: {x['ref']} {x['type']} lines {x['start']}–{x['end']} {x['name']!r}")
    for x in c["type_changed"]:
        rows.append(f"  type changed: {x['binding_key']}: {x['a']} → {x['b']}")
    b = c.get("behaviour") or {}
    if "error" in b:
        rows.append(f"behaviour: not compared ({b['error']})")
    elif b:
        rows.append(f"Behaviour on {b['cases']} common inputs: {_pct(b['stability'])} "
                    f"({b['stability_counts'][0]}/{b['stability_counts'][1]} cards with identical behaviour)")
        for x in b["pairs"]:
            rows.append(f"  {x['a']:<8} ~ {x['b']:<8} Jaccard {x['jaccard']:.3f}")
        for side, key in ((c["run_a"], "unpaired_a"), (c["run_b"], "unpaired_b")):
            if b[key]:
                rows.append(f"  unpaired in {side}: {', '.join(b[key])}")
        for o, a in b["prediction_agreement"].items():
            rows.append(f"  {o}: both runs predict the same value on {a['same_value']} inputs "
                        f"(predicted: {a['cases_predicted'][0]} vs {a['cases_predicted'][1]}; "
                        f"{_pct(a['rate'])}; conflicts inside a run: {a['conflicts_inside_a_run']})")
        rc = b["refined_counts"]
        rows.append("Refined pairs (only inputs where both apply, only shared outputs): "
                    f"{rc['pairs']} pairs, {rc['agreement_1']} agree fully, "
                    f"{rc['agreement_at_least_threshold']} at ≥ {rc['threshold']}")
        for x in b["refined_pairs"]:
            rows.append(f"  {x['a']:<8} ~ {x['b']:<8} agreement {x['agreement']:.4f} on {x['cases']} inputs "
                        f"({', '.join(x['outputs'])})")
        d = b["identity_d48"]
        rows.append(f"Cards matched by D48 identity ({c['run_b']} over {c['run_a']}): "
                    f"{d['by_binding_key'] + d['by_behaviour']}/{d['cards_b']} keep an ID "
                    f"({d['by_binding_key']} by binding key, {d['by_behaviour']} by behaviour), "
                    f"{d['new']} new")
        for m in d["matches"]:
            how = ("binding key" if m["by"] == "binding_key"
                   else f"behaviour {m['agreement']:.4f} on {m['cases']} inputs")
            rows.append(f"  {m['b']:<8} → {m['a']:<8} {how}")
        if d["new_cards"]:
            rows.append(f"  new in {c['run_b']}: {', '.join(d['new_cards'])}")
        if d["not_carried_over"]:
            rows.append(f"  not carried over from {c['run_a']}: {', '.join(d['not_carried_over'])}")
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.evaluate_run",
                                     description="Metrics for a run (and its answer key), "
                                                 "or stability between two runs.")
    parser.add_argument("--repo", required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--run", metavar="RUN_ID")
    group.add_argument("--compare", nargs=2, metavar=("RUN_A", "RUN_B"))
    parser.add_argument("--no-save", action="store_true", help="print only; write nothing to the Store")
    args = parser.parse_args(argv)
    try:
        if args.run:
            m = evaluate(args.repo, args.run)
            if not args.no_save:
                sm.save_evaluation(args.run, "metrics.json", m)
            print(render(m))
        else:
            a, b = args.compare
            for r in (a, b):
                if sm.get_run(r)["repo_key"] != args.repo:
                    raise sm.StoreError(f"{r} is not a {args.repo} run")
            c = compare(a, b)
            if not args.no_save:
                sm.save_evaluation(b, f"compare-{a}.json", c)
            print(render_compare(c))
    except sm.StoreError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
