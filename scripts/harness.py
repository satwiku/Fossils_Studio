"""Run the code under test through its adapter, safely, and build the cases a card is checked on.

CLAUDE.md rule 7: code under test runs only through its adapter, in a subprocess
(`python -I`, 20 s timeout per batch), from the pinned snapshot folder. This module never
imports the adapter or the code under test into the calling process.

    python -m scripts.harness --repo GR --meta
    python -m scripts.harness --repo GR --case '{"item_name": "Aged Brie", "sell_in": 5, "quality": 10}'
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import itertools
import json
import os
import random
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from scripts import settings

TIMEOUT_S = 20
BATCH_SIZE = 500
MAX_CASES = 2000
NUMERIC_TYPES = ("int", "float", "decimal")
META_NAMES = ("REPO_KEY", "INPUTS", "OUTPUTS", "DOMAIN")

# The worker runs in a fresh `python -I` process with cwd = the snapshot root. It writes nothing
# but its JSON result to the real stdout; anything the code under test prints goes to stderr.
_WORKER = r'''
import importlib.util, json, os, sys
adapter_path, snapshot_root = sys.argv[1], sys.argv[2]
out = os.fdopen(os.dup(1), "w", encoding="utf-8")
sys.stdout = sys.stderr
spec = importlib.util.spec_from_file_location("rules_hub_adapter", adapter_path)
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)
adapter.load(snapshot_root)
results = []
for case in json.load(sys.stdin):
    try:
        res = adapter.run_case(case)
        if not isinstance(res, dict):
            raise TypeError("run_case must return a dict, got " + type(res).__name__)
        json.dumps(res)
    except Exception as e:
        res = {"__error__": type(e).__name__ + ": " + str(e)}
    results.append(res)
out.write(json.dumps(results))
out.flush()
'''


class HarnessError(Exception):
    """The adapter or the worker failed (not a single case)."""


# ── adapter metadata ───────────────────────────────────────────────────────────────────


def load_adapter_meta(path: str | Path) -> dict[str, Any]:
    """REPO_KEY, INPUTS, OUTPUTS, DOMAIN read as literals from the adapter's source (nothing runs)."""
    path = Path(path)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    meta: dict[str, Any] = {}
    for stmt in tree.body:
        targets = stmt.targets if isinstance(stmt, ast.Assign) else \
            [stmt.target] if isinstance(stmt, ast.AnnAssign) and stmt.value is not None else []
        for t in targets:
            if isinstance(t, ast.Name) and t.id in META_NAMES:
                try:
                    meta[t.id] = ast.literal_eval(stmt.value)
                except ValueError:
                    raise HarnessError(f"{path}: {t.id} must be a plain literal") from None
    missing = [n for n in META_NAMES if n not in meta]
    if missing:
        raise HarnessError(f"{path}: missing {missing}")
    unknown = sorted(set(meta["DOMAIN"]) ^ set(meta["INPUTS"]))
    if unknown:
        raise HarnessError(f"{path}: DOMAIN and INPUTS must name the same inputs (differ on {unknown})")
    return meta


def adapter_path(cfg: Mapping[str, Any]) -> Path:
    p = Path(cfg["adapter"])
    return p if p.is_absolute() else settings.REPO_ROOT / p


# ── running cases ──────────────────────────────────────────────────────────────────────

_cache: dict[tuple[str, str, str], dict[str, Any]] = {}


def clear_cache() -> None:
    _cache.clear()


def _case_key(case: Mapping[str, Any]) -> str:
    return json.dumps(case, sort_keys=True, ensure_ascii=False)


def _worker_env() -> dict[str, str]:
    """Only what Python needs to start: no API keys or other secrets reach the code under test."""
    keep = ("PATH", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL")
    return {k: os.environ[k] for k in keep if k in os.environ}


def _run_batch(adapter: Path, root: Path, cases: list[dict[str, Any]],
               timeout: float) -> list[dict[str, Any]]:
    try:
        r = subprocess.run([sys.executable, "-I", "-c", _WORKER, str(adapter), str(root)],
                           input=json.dumps(cases), capture_output=True, text=True, cwd=root,
                           env=_worker_env(), timeout=timeout)
    except subprocess.TimeoutExpired:
        return [{"__error__": f"TimeoutError: the batch took longer than {timeout:g} s"} for _ in cases]
    if r.returncode != 0:
        tail = "\n".join(r.stderr.strip().splitlines()[-5:])
        raise HarnessError(f"adapter worker failed (exit {r.returncode}):\n{tail}")
    try:
        results = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise HarnessError(f"adapter worker wrote invalid JSON: {r.stdout[:200]!r}") from None
    if not isinstance(results, list) or len(results) != len(cases):
        raise HarnessError("adapter worker returned the wrong number of results")
    return results


def run_cases(adapter_path: str | Path, snapshot_root: str | Path, cases: Sequence[Mapping[str, Any]],
              timeout: float = TIMEOUT_S, batch_size: int = BATCH_SIZE) -> list[dict[str, Any]]:
    """Outputs of the real code for each case, in order. An exception in `run_case` becomes
    `{"__error__": "<Type>: <msg>"}`; a batch that times out gives that error for each of its
    cases (not cached). Results are cached per (adapter, snapshot, case)."""
    adapter = Path(adapter_path).resolve()
    root = Path(snapshot_root).resolve()
    if not root.is_dir():
        raise HarnessError(f"snapshot folder {root} does not exist")
    akey = hashlib.sha256(adapter.read_bytes()).hexdigest()
    keys = [_case_key(c) for c in cases]
    todo: list[str] = []
    for k in keys:
        if (akey, str(root), k) not in _cache and k not in todo:
            todo.append(k)
    fresh: dict[str, dict[str, Any]] = {}
    for i in range(0, len(todo), batch_size):
        chunk = todo[i:i + batch_size]
        results = _run_batch(adapter, root, [json.loads(k) for k in chunk], timeout)
        for k, res in zip(chunk, results, strict=True):
            fresh[k] = res
            if not str(res.get("__error__", "")).startswith("TimeoutError:"):
                _cache[(akey, str(root), k)] = res
    return [dict(_cache.get((akey, str(root), k)) or fresh[k]) for k in keys]


# ── building cases ─────────────────────────────────────────────────────────────────────


def _numeric_constants(card: Mapping[str, Any], facts: Mapping[str, Any]) -> list[int | float]:
    lines = (card.get("source") or {}).get("lines") or {}
    start, end = lines.get("start", 0), lines.get("end", -1)
    vals = [c["value"] for c in facts.get("constants", [])
            if start <= c["line"] <= end and isinstance(c["value"], (int, float))
            and not isinstance(c["value"], bool)]
    return sorted(set(vals))


def _extend(values: list[Any], typ: str, constants: list[int | float]) -> list[Any]:
    extra = []
    for c in constants:
        for v in (c - 1, c, c + 1):
            if typ == "int":
                if float(v).is_integer():
                    extra.append(int(v))
            else:
                extra.append(v)
    seen = {_case_key({"v": v}) for v in values}
    out = list(values)
    for v in sorted(set(extra)):
        if _case_key({"v": v}) not in seen:
            seen.add(_case_key({"v": v}))
            out.append(v)
    return out


def build_cases(card: Mapping[str, Any], meta: Mapping[str, Any], facts: Mapping[str, Any],
                agent_vectors: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The agent's vectors first, then the product of DOMAIN, where each numeric input's values
    are extended with every numeric constant c in the card's span and c±1. Duplicates removed,
    order stable. Over MAX_CASES: the agent's vectors are kept and the generated cases are
    sampled with random.Random(0) (sample kept in its original order)."""
    names = list(meta["INPUTS"])
    constants = _numeric_constants(card, facts)
    domains = []
    for n in names:
        typ = meta["INPUTS"][n].get("type")
        vals = list(meta["DOMAIN"][n])
        domains.append(_extend(vals, typ, constants) if typ in NUMERIC_TYPES else vals)
    seen: set[str] = set()
    agent: list[dict[str, Any]] = []
    for v in agent_vectors:
        case = dict(v["inputs"] if "inputs" in v else v)  # a test vector or a bare inputs dict
        k = _case_key(case)
        if k not in seen:
            seen.add(k)
            agent.append(case)
    generated: list[dict[str, Any]] = []
    for combo in itertools.product(*domains):
        case = dict(zip(names, combo, strict=True))
        k = _case_key(case)
        if k not in seen:
            seen.add(k)
            generated.append(case)
    room = max(MAX_CASES - len(agent), 0)
    if len(generated) > room:
        idx = sorted(random.Random(0).sample(range(len(generated)), room))
        generated = [generated[i] for i in idx]
    return agent + generated


# ── CLI ────────────────────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    from scripts.snapshot_repo import repo_config, snapshot_dir

    parser = argparse.ArgumentParser(prog="python -m scripts.harness",
                                     description="Run the real code through its adapter (subprocess).")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--meta", action="store_true", help="print the adapter's INPUTS, OUTPUTS and DOMAIN")
    parser.add_argument("--case", action="append", default=[], help="a JSON object of inputs (repeatable)")
    args = parser.parse_args(argv)
    try:
        cfg = repo_config(args.repo)
        apath = adapter_path(cfg)
        if args.meta:
            print(json.dumps(load_adapter_meta(apath), indent=2, sort_keys=True))
        if args.case:
            cases = [json.loads(c) for c in args.case]
            for case, out in zip(cases, run_cases(apath, snapshot_dir(args.repo, cfg["commit"]), cases),
                                 strict=True):
                print(f"{json.dumps(case, sort_keys=True)} -> {json.dumps(out, sort_keys=True)}")
    except (HarnessError, OSError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
