"""Proves the notation design end to end: every answer-key rule, evaluated with
scripts/notation.py, reproduces the real code (run through its adapter) on every
combination of the adapter's DOMAIN values.

Set SNAPSHOT_GR to the cloned repo's root (or let scripts/snapshot_repo.py
create workspace/snapshots/<KEY>/<commit>/ and point there).

The real code runs only through scripts/harness.run_cases: the adapter in a subprocess with a
20 s timeout per batch, from the snapshot folder (CLAUDE.md rule 7, DECISIONS D1).
"""
import itertools
import os
from pathlib import Path

import pytest
import yaml

from scripts.harness import load_adapter_meta, run_cases
from scripts.notation import Evaluator, validate_logic
from scripts.snapshot_repo import repo_config, snapshot_dir

ROOT = Path(__file__).resolve().parents[1]

CASES = [
    ("gilded-rose.yaml", "SNAPSHOT_GR", "GR"),
]


@pytest.mark.parametrize("key_file,env,repo_key", CASES)
def test_answer_key_reproduces_code(key_file, env, repo_key):
    # default: the pinned snapshot made by scripts/snapshot_repo.py
    snapshot = os.environ.get(env) or str(snapshot_dir(repo_key, repo_config(repo_key)["commit"]))
    if not Path(snapshot).is_dir():
        pytest.skip(f"no snapshot at {snapshot}: run `python -m scripts.snapshot_repo --repo {repo_key}` "
                    f"or set {env}")
    key = yaml.safe_load((ROOT / "answer-keys" / key_file).read_text())
    adapter_path = ROOT / key["adapter"]
    meta = load_adapter_meta(adapter_path)
    cards = {r["key"]: r for r in key["rules"] if "logic" in r}
    for k, c in cards.items():
        assert validate_logic(c["logic"]) == [], k
    ev = Evaluator(cards)
    names = list(meta["DOMAIN"])
    cases = [dict(zip(names, combo, strict=True))
             for combo in itertools.product(*(meta["DOMAIN"][n] for n in names))]
    outputs = run_cases(adapter_path, snapshot, cases)
    assert not [o for o in outputs if "__error__" in o], "the adapter raised on some cases"
    mismatches, checked = [], 0
    for inputs, observed in zip(cases, outputs, strict=True):
        for k in cards:
            out = ev.run(k, inputs, observed)
            if out is None:
                continue
            if "holds" in out:
                checked += 1
                if not out["holds"]:
                    mismatches.append((k, inputs, "invariant broken", observed))
                continue
            for name, value in out.items():
                if name in meta["OUTPUTS"]:
                    checked += 1
                    if value != observed[name]:
                        mismatches.append((k, inputs, name, value, observed[name]))
    assert checked > 0
    assert mismatches == [], mismatches[:5]
