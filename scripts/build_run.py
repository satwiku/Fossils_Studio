"""Loop A: one extraction run over one batch (agents/build-orchestrator.md, steps 1–12).

Deterministic Python around a single LLM step (the extractor agent). Files are processed one at a
time in sorted order; a file with zero candidates skips the agent. Each file gets at most one
retry, which carries the failing gates, up to 5 mismatches, disposition problems and schema errors.

In handoff mode the run pauses at the first unanswered request: progress is saved in run.json
(status `waiting_for_handoff`), the next step is printed, and the exit code is 0. `--resume`
continues from there and never redoes a finished file.

    python -m scripts.build_run --repo GR --batch 1 [--mode normal|stability]
    python -m scripts.build_run --resume GR-run-001

Exit codes: 0 completed / completed_with_failures / paused for a handoff; 1 incomplete; 2 failed.
"""
from __future__ import annotations

import argparse
import copy
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts import evaluate_run, jsonio, prompts, settings
from scripts import store_manager as sm
from scripts.check_evidence import (
    EvidenceContext,
    apply_vectors,
    card_key,
    check_dispositions,
    check_extraction,
    failed_gates,
)
from scripts.extract_code_facts import FactsError, facts_for_file, numbered_source, read_source, span_hash
from scripts.harness import HarnessError, adapter_path, load_adapter_meta
from scripts.llm_client import HandoffPending, LLMClient, LLMError, get_client
from scripts.schema_tools import extraction_tool_schema, validate_extraction
from scripts.snapshot_repo import SnapshotError, repo_config, sha256_file, snapshot_dir

EXIT_CODES = {"completed": 0, "completed_with_failures": 0, "incomplete": 1, "failed": 2}
MAX_ATTEMPTS = 2
MAX_LISTED = 30
# DECISIONS D39: candidates the scripts dispose of without asking the agent.
MAIN_GUARD_RE = re.compile(r"""^if\s+(?:__name__\s*==\s*(['"])__main__\1|(['"])__main__\2\s*==\s*__name__)"""
                           r"""\s*:\s*(?:#.*)?$""")
MAIN_GUARD_REASON = 'test_or_fixture: `if __name__ == "__main__":` script entry point (settled by build_run)'
AGENT_SYSTEM_FIELDS = ("id", "version", "binding_key", "history", "evidence", "review", "provenance")
VECTOR_SYSTEM_FIELDS = ("observed", "notation_result", "passed")
RETRY_INSTRUCTION = (
    "Your previous submission for this file had the problems listed here. Fix only what failed and "
    "keep everything else the same. Call submit_extraction again with the COMPLETE extraction for "
    "this file: every card and a disposition for every candidate.")


class RunFailed(Exception):
    """A fatal problem: the run is closed as `failed`."""


def settle(facts: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Dispositions decided in code, before the agent (DECISIONS D39): a module-level
    `if __name__ == "__main__":` guard is never a business rule."""
    return [{"candidate_id": c["id"], "decision": "not_a_rule", "reason": MAIN_GUARD_REASON}
            for c in facts.get("candidates", [])
            if c.get("symbol") == "<module>" and "condition" in c.get("kinds", [])
            and MAIN_GUARD_RE.match(c.get("code", ""))]


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _artifact(run_id: str, relpath: str) -> Path:
    return sm.run_dir(run_id) / relpath


@dataclass
class Run:
    run_id: str
    repo_key: str
    commit: str
    files: list[str]
    root: Path
    adapter: Path
    meta: dict[str, Any]
    client: LLMClient
    model: str
    user: str
    role: str
    out: Callable[[str], None]
    cfg: dict[str, Any] = field(default_factory=dict)
    facts: dict[str, dict[str, Any]] = field(default_factory=dict)
    feedback: dict[str, dict[str, Any]] = field(default_factory=dict)
    identity_notes: list[str] = field(default_factory=list)
    _bctx: Any = None

    # ── bookkeeping ────────────────────────────────────────────────────────────────────

    def stage(self, step: int, name: str, **extra: Any) -> None:
        """Record a step once; a resumed run keeps the first time (DECISIONS D42)."""
        stages = sm.get_run(self.run_id).get("stages", [])
        if any(s.get("name") == name for s in stages):
            return
        sm.update_run(self.run_id, {"stages": stages + [{"step": step, "name": name, "at": _now(), **extra}]})

    def done_files(self) -> set[str]:
        run = sm.get_run(self.run_id)
        disp = _artifact(self.run_id, "dispositions.json")
        saved = set(jsonio.load(disp)) if disp.exists() else set()
        return set(run.get("files", {})) | saved

    # ── steps 2–4 ──────────────────────────────────────────────────────────────────────

    def verify_snapshot(self, manifest: Mapping[str, Any]) -> None:
        if not self.root.is_dir():
            raise RunFailed(f"no snapshot at {self.root}: run `python -m scripts.snapshot_repo "
                            f"--repo {self.repo_key}` first")
        bad = [f["path"] for f in manifest.get("files", [])
               if not (self.root / f["path"]).is_file() or sha256_file(self.root / f["path"]) != f["sha256"]]
        if bad:
            raise RunFailed(f"snapshot {self.root} does not match the manifest: {bad[:5]}")

    def load_or_save(self, relpath: str, make: Callable[[], Any]) -> Any:
        p = _artifact(self.run_id, relpath)
        if p.exists():
            return jsonio.load(p)
        obj = make()
        sm.save_run_artifact(self.run_id, relpath, obj)
        return obj

    def prepare(self) -> None:
        for path in self.files:  # step 3
            self.facts[path] = self.load_or_save(f"facts/{path}.json",
                                                 lambda p=path: facts_for_file(self.root, p))
        self.stage(3, "facts", files=len(self.files))
        for path in self.files:  # step 4
            self.feedback[path] = self.load_or_save(f"feedback/{path}.json",
                                                    lambda p=path: sm.frozen_and_feedback(self.repo_key, p))
        self.stage(4, "feedback", frozen=sum(len(f["frozen"]) for f in self.feedback.values()),
                   feedback=sum(len(f["feedback"]) for f in self.feedback.values()))

    # ── step 5: the agent ──────────────────────────────────────────────────────────────

    def user_text(self, path: str, facts: dict[str, Any], settled: list[dict[str, Any]],
                  retry: dict[str, Any] | None) -> str:
        fb = self.feedback[path]
        return prompts.extractor_user(prompts.bundle(
            self.repo_key, self.commit, path, facts["language"], numbered_source(self.root, path), facts,
            self.meta, fb["frozen"], fb["feedback"], retry, settled))

    def attempt(self, path: str, n: int, user_text: Callable[[], str]) -> dict[str, Any]:
        """The saved attempt, or a new agent call (which may raise HandoffPending)."""
        rel = f"extraction/{path}.attempt{n}.json"
        p = _artifact(self.run_id, rel)
        if p.exists():
            return jsonio.load(p)
        sm.update_run(self.run_id, {"pending": {"path": path, "attempt": n}})
        tool_input, usage = self.client.call_tool(prompts.extractor_system(), user_text(),
                                                  prompts.TOOL_NAME, extraction_tool_schema(), self.model,
                                                  settings.MAX_TOKENS, run_id=self.run_id)
        at = _now()
        record = {"path": path, "attempt": n, "provider": usage["provider"], "model": usage["model"],
                  "key": usage["key"], "prompt_version": prompts.prompt_version(), "extracted_at": at,
                  "tool_input": tool_input}
        llm_dir = _artifact(self.run_id, "llm")
        nnn = len(list(llm_dir.glob("*.json"))) + 1 if llm_dir.exists() else 1
        sm.save_run_artifact(self.run_id, f"llm/{nnn:03d}.json",
                             {**usage, "prompt_version": prompts.prompt_version(), "path": path, "attempt": n,
                              "tool_name": prompts.TOOL_NAME, "at": at})
        sm.save_run_artifact(self.run_id, rel, record)
        return record

    # ── steps 6–7 ──────────────────────────────────────────────────────────────────────

    def fill_system_fields(self, card: Mapping[str, Any], path: str, lines: list[str],
                           record: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
        """Step 6. Remove what an agent must not write; add the system fields."""
        c = copy.deepcopy(dict(card))
        ref = c.get("draft_ref", "?")
        warn: list[str] = []
        for f in AGENT_SYSTEM_FIELDS:
            if f in c:
                c.pop(f)
                warn.append(f"{ref}: removed agent-written system field {f!r}")
        if c.get("status") not in (None, "draft"):
            warn.append(f"{ref}: status {c['status']!r} replaced by 'draft'")
        c["schema_version"], c["status"] = "1.0", "draft"
        src = c["source"] if isinstance(c.get("source"), dict) else {}
        c["source"] = src
        for f, v in (("repo_key", self.repo_key), ("commit", self.commit),
                     ("language", self.facts[path]["language"])):
            if f in src and src[f] != v:
                warn.append(f"{ref}: source.{f} {src[f]!r} replaced")
            src[f] = v
        if src.pop("span_hash", None) is not None:
            warn.append(f"{ref}: removed agent-written source.span_hash")
        ln = src.get("lines")
        if (src.get("path") == path and isinstance(ln, dict) and isinstance(ln.get("start"), int)
                and isinstance(ln.get("end"), int) and 1 <= ln["start"] <= ln["end"] <= len(lines)):
            src["span_hash"] = span_hash(lines, ln["start"], ln["end"])
        for v in c.get("test_vectors") or []:
            if isinstance(v, dict):
                for f in VECTOR_SYSTEM_FIELDS:
                    if v.pop(f, None) is not None:
                        warn.append(f"{ref}: removed agent-written test_vectors[].{f}")
        c["provenance"] = {"run_id": self.run_id, "model": record["model"],
                           "prompt_version": record["prompt_version"], "extracted_at": record["extracted_at"],
                           "attempt": record["attempt"]}
        return c, warn

    def evaluate(self, path: str, record: Mapping[str, Any], ctx: EvidenceContext,
                 settled: list[dict[str, Any]]) -> dict[str, Any]:
        """Steps 6–7 for one attempt: fill system fields, schema, evidence and disposition checks."""
        out = record["tool_input"] if isinstance(record.get("tool_input"), dict) else {}
        schema_errors = validate_extraction(out)
        if out.get("path") != path:
            schema_errors.append(f"path: must be {path!r}, got {out.get('path')!r}")
        _, _, lines = read_source(self.root, path)
        cards: list[dict[str, Any]] = []
        warnings: list[str] = []
        seen: set[str] = set()
        for i, raw in enumerate(out.get("cards") if isinstance(out.get("cards"), list) else []):
            ref = raw.get("draft_ref") if isinstance(raw, dict) else None
            if not isinstance(ref, str) or ref in seen:
                schema_errors.append(f"cards[{i}].draft_ref: every card needs its own draft_ref (d1, d2, …)")
                continue
            seen.add(ref)
            card, warn = self.fill_system_fields(raw, path, lines, record)
            cards.append(card)
            warnings += warn
        raw_disp = out.get("dispositions") if isinstance(out.get("dispositions"), list) else []
        settled_ids = {d["candidate_id"] for d in settled}
        dispositions = []
        for d in raw_disp:
            if not isinstance(d, dict):
                continue
            if d.get("candidate_id") in settled_ids:  # the code's disposition wins
                warnings.append(f"{d['candidate_id']}: ignored the agent's disposition "
                                "of a settled candidate")
                continue
            dispositions.append(d)
        try:
            check = check_extraction(cards, dispositions, ctx.facts, ctx)
            crash = None
        except Exception as e:  # a malformed card must fail the file, not the run
            check, crash = None, f"{type(e).__name__}: {e}"
        failing = [] if check is None else [k for k, r in check["cards"].items() if not r["passed"]]
        ok = (not schema_errors and crash is None and not failing and check is not None
              and check["dispositions"]["passed"])
        return {"cards": cards, "dispositions": dispositions, "check": check, "crash": crash,
                "schema_errors": schema_errors, "warnings": warnings, "failing": failing, "ok": ok}

    def save_check(self, path: str, n: int, ev: Mapping[str, Any]) -> None:
        """`checks/<path>.attempt<N>.json`: per-card pass/fail of one attempt (for the first-try rate)."""
        check = ev["check"]
        cards = {card_key(c): {"passed": bool(check and check["cards"][card_key(c)]["passed"]),
                               "failed_gates": failed_gates(check["cards"][card_key(c)]) if check else []}
                 for c in ev["cards"]}
        sm.save_run_artifact(self.run_id, f"checks/{path}.attempt{n}.json",
                             {"path": path, "attempt": n, "ok": ev["ok"], "cards": cards,
                              "dispositions_passed": bool(check and check["dispositions"]["passed"]),
                              "schema_errors": len(ev["schema_errors"]), "check_error": ev["crash"]})

    @staticmethod
    def retry_payload(record: Mapping[str, Any], ev: Mapping[str, Any]) -> dict[str, Any]:
        failures = []
        check = ev["check"]
        names = {card_key(c): c.get("name") for c in ev["cards"]}
        for ref in ev["failing"]:
            r = check["cards"][ref]
            gates = failed_gates(r)
            failures.append({"draft_ref": ref, "name": names.get(ref), "failed_gates": gates,
                             "messages": {g: r["gates"][g]["messages"] for g in gates},
                             "mismatch_count": r["mismatch_count"], "mismatches": r["mismatches"][:5]})
        return {"attempt": record["attempt"] + 1, "instruction": RETRY_INSTRUCTION,
                "previous_submission": record["tool_input"],
                "schema_errors": ev["schema_errors"][:MAX_LISTED],
                "card_failures": failures,
                "disposition_problems": (check["dispositions"]["messages"][:MAX_LISTED] if check else []),
                "check_error": ev["crash"]}

    # ── steps 5–8 for one file ─────────────────────────────────────────────────────────

    def process_file(self, path: str) -> dict[str, Any]:
        facts = self.facts[path]
        settled = settle(facts)
        settled_ids = {d["candidate_id"] for d in settled}
        agent_facts = {**facts, "candidates": [c for c in facts["candidates"] if c["id"] not in settled_ids]}
        try:
            registry = {c["id"]: c for c in sm.list_cards(self.repo_key)}
        except sm.StoreError:
            registry = {}
        ctx = EvidenceContext(facts=agent_facts, snapshot_root=self.root, adapter_path=self.adapter,
                              meta=self.meta, registry=registry)
        if not agent_facts["candidates"]:  # nothing left for the agent: it is skipped
            ev = {"cards": [], "dispositions": [], "check": None, "crash": None, "warnings": []}
            return self.save(path, ev, ctx, attempts=0, settled=settled)
        record = self.attempt(path, 1, lambda: self.user_text(path, agent_facts, settled, None))
        ev = self.evaluate(path, record, ctx, settled)
        self.save_check(path, 1, ev)
        attempts = 1
        if not ev["ok"] and MAX_ATTEMPTS > 1:
            retry = self.retry_payload(record, ev)
            record = self.attempt(path, 2, lambda: self.user_text(path, agent_facts, settled, retry))
            ev = self.evaluate(path, record, ctx, settled)
            self.save_check(path, 2, ev)
            attempts = 2
        return self.save(path, ev, ctx, attempts, settled)

    def identity(self, drafts: Mapping[str, Mapping[str, Any]], candidates: Mapping[str, Mapping[str, Any]],
                 existing: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
        """D48 step 2: drafts that behave like an existing card at the same path and symbol, with
        the same output names (agreement ≥ 0.99 on the adapter's input grid), keep its ID.
        If the behaviour can't be computed, no draft is matched this way (noted on the file)."""
        from scripts.behaviour import BehaviourContext, identity_matches
        try:
            if self._bctx is None:
                self._bctx = BehaviourContext(self.adapter, self.root)
            new = self._bctx.tables({**existing, **drafts}, sorted(drafts))
            old = self._bctx.tables(existing, sorted(candidates))
            return identity_matches(new, old, drafts, candidates)
        except Exception as e:  # never fail a run over identity: fall back to new IDs
            self.identity_notes.append(f"behaviour identity not computed: {type(e).__name__}: {e}")
            return {}

    def save(self, path: str, ev: Mapping[str, Any], ctx: EvidenceContext, attempts: int,
             settled: list[dict[str, Any]]) -> dict[str, Any]:
        """Step 8, plus the file's coverage (step 9 input)."""
        savable, unsaved = [], []
        for c in ev["cards"]:
            if (c.get("source") or {}).get("path") != path:
                unsaved.append({"draft_ref": card_key(c), "reason": f"source.path is not {path}"})
                continue
            try:
                sm.binding_key(c)
            except sm.StoreError as e:
                unsaved.append({"draft_ref": card_key(c), "reason": str(e)})
                continue
            savable.append(c)
        evidence: dict[str, dict[str, Any]] = {}
        to_save = []
        for c in savable:
            ref = card_key(c)
            if ev["check"] is None:
                evidence[ref] = {"passed": False, "note": f"evidence check crashed: {ev['crash']}"}
                to_save.append(c)
            else:
                r = ev["check"]["cards"][ref]
                evidence[ref] = {k: v for k, v in r.items() if k != "test_vectors"}
                to_save.append(apply_vectors(c, r))
        all_disp = list(ev["dispositions"]) + list(settled)
        mapping = sm.save_drafts(self.run_id, path, to_save, all_disp, evidence, user=self.user,
                                 role=self.role, identity=self.identity)
        notes, self.identity_notes = self.identity_notes, []
        statuses: dict[str, str] = {}
        stability = sm.get_run(self.run_id)["mode"] == "stability"
        for c in savable:
            ref = card_key(c)
            state = "in_review" if evidence[ref].get("passed") is True else "evidence_failed"
            cid = mapping[ref]
            if not stability and sm.CARD_ID_RE.match(cid) and sm.get_card(cid).get("status") in sm.FROZEN:
                state = "frozen_skipped"
            statuses[cid] = state
        # coverage: a candidate is covered by exactly one valid disposition (to a saved card)
        by_cand: dict[str, list[dict[str, Any]]] = {}
        for d in all_disp:
            by_cand.setdefault(d.get("candidate_id"), []).append(d)
        missing = []
        for cand in self.facts[path]["candidates"]:
            rows = by_cand.get(cand["id"], [])
            if len(rows) != 1 or not check_dispositions(savable, rows, {"candidates": [cand]},
                                                        ctx.registry)["passed"]:
                missing.append(cand["id"])
        n = len(self.facts[path]["candidates"])
        return {"candidates": n, "covered": n - len(missing), "cards": len(statuses),
                "in_review": sum(s == "in_review" for s in statuses.values()),
                "evidence_failed": sum(s == "evidence_failed" for s in statuses.values()),
                "frozen_skipped": sum(s == "frozen_skipped" for s in statuses.values()),
                "settled": len(settled), "card_ids": statuses, "unsaved": unsaved, "attempts": attempts,
                "agent": attempts > 0,
                "missing": missing, "warnings": (list(ev["warnings"]) + notes)[:MAX_LISTED]}


# ── the run ────────────────────────────────────────────────────────────────────────────


def _token_total(run_id: str, key: str) -> int | None:
    llm_dir = _artifact(run_id, "llm")
    vals = [jsonio.load(p).get(key) for p in sorted(llm_dir.glob("*.json"))] if llm_dir.exists() else []
    nums = [v for v in vals if isinstance(v, int)]
    return sum(nums) if nums else None


def _print_pause(r: Run, e: HandoffPending, path: str, out: Callable[[str], None]) -> None:
    done = r.done_files()
    remaining = [p for p in r.files
                 if p not in done and len(r.facts[p]["candidates"]) > len(settle(r.facts[p]))]
    size = e.path.stat().st_size if e.path.exists() else 0
    why = {"rejected": "The previous answer did not match the schema; a corrected request was written.",
           "waiting": "This request has no answer yet.", "new": "A new request was written."}[e.reason]
    out(f"Run {r.run_id} is waiting for a handoff answer ({path}).")
    out(f"  {why}")
    out(f"  Request: {e.path}  ({size:,} bytes)")
    out(f"  Files that still need the agent: {len(remaining)} ({', '.join(remaining)})")
    out("Next step:")
    out(f"  1. Open a NEW Claude Code window in: {e.path.parent}")
    out(f"  2. Paste: Read {e.path.name} and follow it exactly. Write only the JSON it asks for to "
        f"response-{e.n:03d}.json in this folder. Don't open any other file.")
    out(f"  3. When response-{e.n:03d}.json exists, run here: "
        f"python -m scripts.build_run --resume {r.run_id}")


def run(repo_key: str | None = None, batch: int | None = None, mode: str = "normal",
        resume: str | None = None, client: LLMClient | None = None, cfg: Mapping[str, Any] | None = None,
        user: str = sm.SYSTEM, role: str = "runner", out: Callable[[str], None] = print) -> int:
    """Start (or resume) a run. Returns the exit code."""
    if resume:
        state = sm.get_run(resume)
        if state["status"] in sm.RUN_FINAL:
            out(f"Run {resume} is already {state['status']}; nothing to do.")
            return EXIT_CODES[state["status"]]
        repo_key, batch, run_id = state["repo_key"], state["batch"], resume
    if repo_key is None or batch is None:
        raise RunFailed("give --repo and --batch, or --resume <run_id>")
    cfg = dict(cfg) if cfg is not None else repo_config(repo_key)
    manifest = sm.get_manifest(repo_key)
    if manifest.get("commit") != cfg["commit"]:
        raise RunFailed(f"{repo_key}: the Store manifest is for commit {manifest.get('commit')}, "
                        f"the config pins {cfg['commit']}; "
                        f"run `python -m scripts.snapshot_repo --repo {repo_key}`")
    batches = {b["batch"]: b["files"] for b in manifest.get("batches", [])}
    if batch not in batches:
        raise RunFailed(f"{repo_key}: no batch {batch} (batches: {sorted(batches)})")
    if not resume:
        run_id = sm.start_run(repo_key, batch, mode, user=user, role=role)  # step 1
        sm.update_run(run_id, {"files": {}, "pending": None, "stages": [{"step": 1, "name": "start",
                                                                         "at": _now()}]})
        out(f"Started {run_id} ({repo_key} batch {batch}, mode {mode}).")
    else:
        prev = sm.get_run(run_id)
        sm.update_run(run_id, {"status": "running", "resumed_at": prev.get("resumed_at", []) + [_now()]})
        out(f"Resuming {run_id}.")

    apath = adapter_path(cfg)
    r = Run(run_id=run_id, repo_key=repo_key, commit=cfg["commit"], files=sorted(batches[batch]),
            root=snapshot_dir(repo_key, cfg["commit"]), adapter=apath, meta={}, client=client or get_client(),
            model=settings.EXTRACT_MODEL, user=user, role=role, out=out, cfg=cfg)
    path = ""
    try:
        r.verify_snapshot(manifest)  # step 2
        r.stage(2, "snapshot", root=str(r.root))
        r.meta = load_adapter_meta(apath)
        r.prepare()  # steps 3–4
        for path in r.files:  # steps 5–8, one file at a time
            if path in r.done_files():
                continue
            summary = r.process_file(path)
            files = {**sm.get_run(run_id).get("files", {}), path: summary}
            sm.update_run(run_id, {"files": files, "pending": None})
            out(f"  {path}: {summary['candidates']} candidates, {summary['cards']} cards "
                f"({summary['in_review']} in_review, {summary['evidence_failed']} evidence_failed), "
                f"attempts {summary['attempts']}")
        r.stage(5, "extract", files=len(r.files))
    except HandoffPending as e:
        sm.update_run(run_id, {"status": "waiting_for_handoff",
                               "pending": {**(sm.get_run(run_id).get("pending") or {}), "path": path,
                                           "request": str(e.path)}},
                      commit_op="pause_run", user=user, role=role)
        _print_pause(r, e, path, out)
        return 0
    except (RunFailed, HarnessError, LLMError, SnapshotError, FactsError, sm.StoreError) as e:
        sm.finish_run(run_id, "failed", {"error": f"{type(e).__name__}: {e}"}, user=user, role=role)
        out(f"Run {run_id} failed: {e}")
        return EXIT_CODES["failed"]
    return finish(r, mode=sm.get_run(run_id)["mode"])


def finish(r: Run, mode: str) -> int:
    """Steps 9–12: coverage, regenerate, metrics, finish; then print the counts and lint."""
    files = sm.get_run(r.run_id).get("files", {})
    total = sum(f["candidates"] for f in files.values())
    covered = sum(f["covered"] for f in files.values())
    pct = 100.0 if total == 0 else round(100.0 * covered / total, 1)
    missing = sorted(c for f in files.values() for c in f["missing"])
    r.stage(9, "coverage", candidates=total, covered=covered, coverage_pct=pct, missing=missing[:MAX_LISTED])
    if mode == "normal":
        sm.regenerate(r.repo_key, user=r.user, role=r.role)  # step 10
        r.stage(10, "regenerate")
    else:
        r.stage(10, "regenerate", skipped="stability runs write no cards")
    problems = sm.lint(r.repo_key)
    llm_dir = _artifact(r.run_id, "llm")
    counts = {
        "files": len(files), "files_with_agent": sum(1 for f in files.values() if f["agent"]),
        "candidates": total, "covered": covered, "coverage_pct": pct, "missing": missing,
        "cards": sum(f["cards"] for f in files.values()),
        "in_review": sum(f["in_review"] for f in files.values()),
        "evidence_failed": sum(f["evidence_failed"] for f in files.values()),
        "frozen_skipped": sum(f.get("frozen_skipped", 0) for f in files.values()),
        "unsaved": sum(len(f["unsaved"]) for f in files.values()),
        "settled": sum(f.get("settled", 0) for f in files.values()),
        "retried_files": sum(1 for f in files.values() if f["attempts"] > 1),
        "llm_calls": len(list(llm_dir.glob("*.json"))) if llm_dir.exists() else 0,
        "llm_requests": evaluate_run.llm_requests(r.run_id)["llm_requests"],
        "input_tokens": _token_total(r.run_id, "input_tokens"),
        "output_tokens": _token_total(r.run_id, "output_tokens"),
        "lint_problems": len(problems),
    }
    if covered < total:
        status = "incomplete"
    elif counts["evidence_failed"] or counts["unsaved"]:
        status = "completed_with_failures"
    else:
        status = "completed"
    try:  # step 11; the metrics file rides in the finish_run commit
        metrics = evaluate_run.evaluate(r.repo_key, r.run_id, cfg=r.cfg)
        metrics["status"] = status
        sm.save_evaluation(r.run_id, "metrics.json", metrics)
        r.stage(11, "metrics")
    except Exception as e:  # metrics must never fail a finished extraction
        r.stage(11, "metrics", error=f"{type(e).__name__}: {e}")
    sm.finish_run(r.run_id, status, counts, user=r.user, role=r.role)  # step 12
    r.out(f"Run {r.run_id}: {status}")
    r.out(f"  candidates {total} | cards {counts['cards']} | in_review {counts['in_review']} | "
          f"evidence_failed {counts['evidence_failed']} | coverage {pct}%")
    if missing:
        r.out(f"  missing dispositions: {', '.join(missing[:10])}{' …' if len(missing) > 10 else ''}")
    r.out("  lint: OK" if not problems else f"  lint: {len(problems)} problem(s)")
    for p in problems:
        r.out(f"    - {p}")
    return EXIT_CODES[status]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.build_run",
                                     description="Loop A: extract Rule Cards for one batch of files.")
    parser.add_argument("--repo")
    parser.add_argument("--batch", type=int)
    parser.add_argument("--mode", choices=sm.MODES, default="normal")
    parser.add_argument("--resume", metavar="RUN_ID")
    parser.add_argument("--user", default=sm.SYSTEM)
    args = parser.parse_args(argv)
    if args.resume and (args.repo or args.batch):
        parser.error("--resume takes no --repo or --batch (they come from run.json)")
    if not args.resume and (not args.repo or args.batch is None):
        parser.error("give --repo and --batch, or --resume <run_id>")
    try:
        return run(repo_key=args.repo, batch=args.batch, mode=args.mode, resume=args.resume, user=args.user)
    except (RunFailed, sm.StoreError, SnapshotError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_CODES["failed"]


if __name__ == "__main__":
    sys.exit(main())
