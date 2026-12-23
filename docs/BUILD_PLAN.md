# Build plan for Claude Code (iteration 1)

How to use this file:
1. Unzip this starter pack into the root of your Fossils Studio repo, open the repo in VS Code, and open the Claude Code panel.
2. Paste the **Kickoff prompt** once. It's the same text as `docs/history/PASTE_THIS_FIRST.md`.
3. Then paste one milestone prompt at a time. Review the diff and run the acceptance commands yourself. Commit (`git commit -m "M<n>: …"`) before starting the next milestone.
4. If something drifts, paste: *"Re-read CLAUDE.md and docs/ARCHITECTURE.md, then check your last change against them."*

Already in the pack (don't rewrite these; extend them): `CLAUDE.md`, `docs/CONTEXT.md`, `docs/ARCHITECTURE.md`, `skills/schemas/*.json`, `skills/**`, `agents/*.md`, `scripts/notation.py`, `adapters/*.py`, `answer-keys/*.yaml`, `config/*.yaml`, `tests/test_answer_keys.py`, `.env.example`.

| Milestone | Result | Depends on |
|---|---|---|
| M0 | Project skeleton, tooling, settings | none |
| M1 | Schema tools + **Store** (`store_manager.py`) + generated views | M0 |
| M2 | Snapshot + **AST code facts** | M1 |
| M3 | Test harness + **evidence check** (E1–E7) | M2 |
| M4 | LLM client + **extractor agent** + `build_run.py` (Loop A, run 1) | M3 |
| M5 | Evaluation: coverage, precision, recall, stability | M4 |
| M6 | Fossils Studio **API** + mock login (3 roles) | M5 |
| M7 | Fossils Studio **web**: Runner + SME Reviewer | M6 |
| M8 | **Run n+1** feedback loop | M7 |
| M9 | **General** login: catalog, graph, Ask (Explain agent) | M8 |
| M10 | Stretch: policy trace (requirements doc vs approved cards) | M9 |

---

## Kickoff prompt (paste once)

```
You are building "Rules Hub" iteration 1 inside this repository (Fossils Studio).

Read these files completely before doing anything:
- CLAUDE.md
- docs/CONTEXT.md
- docs/ARCHITECTURE.md
- docs/BUILD_PLAN.md
- docs/LOCAL_SETUP.md (we work locally first: LLM_PROVIDER=handoff, no API key)
Then read every file in agents/, skills/ (including skills/schemas/ and skills/examples/),
adapters/, config/, and scripts/notation.py.

Rules for this whole project:
- Follow CLAUDE.md. Where documents disagree, CLAUDE.md wins.
- Work one milestone at a time, in the order in docs/BUILD_PLAN.md. After each milestone run its
  acceptance commands, show me the output, and stop for my review.
- The files marked PARKED are Loop B (now under `parked/`). Leave them as they are.
- Never put anything from answer-keys/ into a prompt, skill, agent file or LLM fixture.

In this first reply, don't write code. Reply with:
1. A 10-line summary of the architecture in your own words.
2. The non-negotiable rules from CLAUDE.md as a checklist you will follow.
3. Any contradictions or gaps you found between the documents.
4. Your plan for milestone M0 only.
```

---

## M0: Project skeleton

```
Implement milestone M0 from docs/BUILD_PLAN.md. Follow CLAUDE.md. Stop when the acceptance
criteria pass and show me their output.
```

**Build**
- `pyproject.toml`: package name `fossils-studio`; Python ≥ 3.11. Dependencies: `jsonschema`, `pyyaml`, `anthropic`, `fastapi`, `uvicorn`, `pydantic`, `python-dotenv`. Dev extras: `pytest`, `ruff`, `httpx`. Ruff line length 110. Pytest `testpaths = ["tests"]`.
- Make `scripts/` and `studio/` importable packages (`__init__.py`). Update `tests/test_answer_keys.py` to `from scripts.notation import …`.
- `scripts/settings.py`: loads `.env`, exposes `STORE_DIR`, `WORKSPACE_DIR`, `HANDOFF_DIR` (expand `~`), `LLM_PROVIDER`, the model names, `MAX_TOKENS` and `REPO_ROOT`. `load_repos()` reads `config/repos.yaml`; `load_users()` reads `config/users.yaml`.
- `scripts/jsonio.py`: `dump(obj, path)` (sorted keys, 2-space indent, trailing newline, atomic temp file + rename) and `load(path)`.
- `docs/DECISIONS.md` with a header.

**Acceptance**
```
pip install -e ".[dev]" && ruff check . && pytest -q        # answer-key test is skipped (no snapshots yet)
python -c "from scripts.settings import load_repos; print([r['key'] for r in load_repos()])"   # ['GR']
```

---

## M1: Schema tools, Store and generated views

```
Implement milestone M1 from docs/BUILD_PLAN.md: schema tools, scripts/store_manager.py and the
generated views. store_manager is the ONLY writer to store/. Write the tests listed. Stop when the
acceptance criteria pass and show me store/generated/DEMO/rules.md.
```

**Build: `scripts/schema_tools.py`**
- `validate_card(card) -> list[str]`: JSON Schema errors as readable strings (path + message).
- `extraction_tool_schema() -> dict`: `skills/schemas/extraction-output.schema.json` with `skills/schemas/rule-card.schema.json` **inlined** (no external `$ref`s; keep the internal `$defs`), ready to use as a tool `input_schema`.

**Build: `scripts/store_manager.py`** (functions + CLI `python -m scripts.store_manager <cmd>`)
- The Store is a git repo at `STORE_DIR` (created by `init_store()`, with git user `fossils-studio`). Layout exactly as in ARCHITECTURE §10.
- Every mutating function: take a portable lock on `store/.lock` (create it with `os.open(..., O_CREAT | O_EXCL)`, retry for up to 10 s, delete it afterwards; this works on macOS, Linux and Windows) and write with `jsonio.dump`. Card and review writes (`register_repo`, `start_run`, `save_drafts`, `record_review`, `flag_missed_rule`, `finish_run`, `regenerate`) then make **one** git commit with message `"<op> <ids|run> by <user>:<role>"`. `save_run_artifact` writes without committing; its files are included in the next `save_drafts` or `finish_run` commit.
- `register_repo(cfg) -> manifest` (the files and batches are filled in by M2).
- `start_run(repo_key, batch, mode="normal"|"stability") -> run_id` with format `<KEY>-run-<NNN>`. `finish_run(run_id, status, counts)`. `save_run_artifact(run_id, relpath, obj)`.
- `save_drafts(run_id, path, cards, dispositions, evidence) -> dict[draft_ref, id]`:
  - compute `binding_key`
  - reuse the ID of an existing card with the same binding key, or the `redraft_of` ID in notes; otherwise assign the next `<KEY>-R<NNN>`
  - rewrite `depends_on` draft refs to IDs
  - set `version` to `0.<run number>.0`
  - set status to `in_review` (evidence passed) or `evidence_failed`
  - never overwrite a card whose status is `approved` / `approved_with_edits`
  - in `mode="stability"`, write nothing to `cards/`; keep everything under the run folder
- `record_review(card_id, user, action, tags, notes, edited_card=None)`:
  - enforce the transition table (ARCHITECTURE §6), including `approve_with_edits` on an already-approved card
  - `reject` requires ≥ 1 tag from the schema enum
  - `approve_with_edits` requires an `edited_card` that passes `validate_card` and has already passed the evidence check (the caller passes the evidence result)
  - versions: `1.0.0` on first approval; edits to wording are a minor bump; edits to `logic`, `inputs` or `outputs` are a major bump
  - append to `reviews/<KEY>.jsonl` and to the card's `history`
- `flag_missed_rule(repo_key, candidate_id, user, notes)`: appends a review event tagged `missed_rule`.
- `get_card`, `list_cards(repo_key, status=None, type=None)`, `frozen_and_feedback(repo_key, path) -> {"frozen": [...], "feedback": [...]}` (shape in `skills/sme-feedback-loop.md`).
- `lint(repo_key) -> list[str]`: missing `depends_on` targets, cycles, duplicate binding keys, cards that fail the schema.
- `regenerate(repo_key)` writes `generated/<KEY>/`:
  - `rules.md`:
    1. header (repo, commit, timestamp, counts by status)
    2. rule index table (ID, name, type, status, `path:start–end`)
    3. a Mermaid `flowchart LR` built from `depends_on`
    4. one section per card in this order: header table (type, symbol, source @ short commit, depends on, **feeds** = reverse `depends_on`, status, version), "In plain English", Inputs, Outputs, Logic (rendered with `notation.render`; decisions as numbered `WHEN … THEN …` lines with `OTHERWISE`), Parameters, Exceptions, Verification (E7: cases checked and passed), Notes
  - `coverage.md`: per file, every candidate with its disposition and reason.
  - `graph.json`: `{nodes: [{id, name, type, status}], edges: [{from, to}]}`.
  - `search.sqlite`: FTS5 table `cards(id UNINDEXED, repo UNINDEXED, status UNINDEXED, type, name, statement, logic_text, terms)`.
- CLI: `init`, `list --repo`, `show <id>`, `lint --repo`, `regenerate --repo`, and `demo-seed` (loads `skills/examples/*.json` into repo key `DEMO`, approves one, rejects one with a tag, then regenerates).

**Tests (`tests/test_schema.py`, `tests/test_store.py`, using a temporary `STORE_DIR`)**
- Golden examples validate. `extraction_tool_schema()` contains no external `$ref`.
- Saving a draft assigns `X-R001`. Saving again with the same binding key keeps `X-R001`. A new binding key gives `X-R002`.
- An invalid transition (for example `rejected → approved`) raises. `reject` without tags raises.
- Approve gives `1.0.0`. An edit to logic in a later approval gives `2.0.0`.
- Each committing call adds exactly one git commit; `save_run_artifact` adds none, and its file appears in the next `save_drafts` / `finish_run` commit.
- `lint` reports a planted cycle and a missing dependency.
- `regenerate` writes all four outputs. `rules.md` contains every card ID and a "Feeds" line.

**Acceptance**
```
pytest -q && ruff check .
python -m scripts.store_manager init && python -m scripts.store_manager demo-seed
git -C store log --oneline | head        # one commit per operation
```

---

## M2: Snapshot and AST code facts

```
Implement milestone M2 from docs/BUILD_PLAN.md: scripts/snapshot_repo.py and
scripts/extract_code_facts.py. Pure Python, no LLM. Write the tests listed. Stop when the acceptance
criteria pass and show me the candidate list for python/gilded_rose.py.
```

**Build: `scripts/snapshot_repo.py --repo GR [--from-folder <path>]`**
- Default: clone the repo URL into `workspace/sources/<repo name>` (reuse it if it's already there) and check out the pinned commit. With `--from-folder`, use an existing local copy instead: if it has a `.git` folder, verify `git rev-parse HEAD` equals the pinned commit; otherwise record `"commit_verified": false` in the manifest.
- Then: Copy the `scope_paths` and `policy_docs` into `workspace/snapshots/<KEY>/<commit>/`, keeping their relative paths. Skip `__pycache__/` and `.git/`.
- Files = scope files matching `include`, sorted. Record each file's sha256. Batches = consecutive groups of `batch_size`.
- Write the manifest through `store_manager.register_repo`. Re-running is a no-op when the hashes match. A hash mismatch is an error.

**Build: `scripts/extract_code_facts.py`**
- `facts_for_file(snapshot_root, path) -> dict` in the format in ARCHITECTURE §5:
  - **Symbols:** every module, class, function, method and nested function, with a qualified name (`Class.method`, `outer.inner`), `lines` (from `lineno`/`end_lineno`), `span_hash` (sha256 of the lines, each with trailing whitespace stripped, joined with `\n`), `params` and `calls` (names of called functions).
  - **Candidates:** one per (innermost symbol, line), with `kinds` ⊆ {condition, calculation, exception, lookup, constant_table}, by the rules in ARCHITECTURE §5. Include `code` (the stripped source line), `names` (dotted names read) and `constants`. Module-level candidates use symbol `<module>`.
  - **Constants:** numeric and string constants inside symbols, with their line numbers. Skip docstrings.
- `numbered_source(snapshot_root, path) -> str`: each line as `f"{n:>4}| {text}"`.
- Output is deterministic: sorted lists, and `jsonio.dump` for files. CLI: `--repo GR --path python/gilded_rose.py` prints JSON.

**Tests (`tests/test_facts.py`; skipped if the snapshot is missing)**
- GR: symbol `GildedRose.update_quality` covers lines 8–36. Candidates exist on lines 10, 11, 13, 15, 16, 18, 21, 24, 25, 26, 33 and 36. Constants include 0, 50, 11 and 6. Symbols `Item.__init__` and `Item.__repr__` exist.
- `python/texttest_fixture.py` and the test files produce symbols and candidates but no rules; that's checked later by the dispositions.
- Running twice gives byte-identical JSON.
- Point `tests/test_answer_keys.py` at the snapshots automatically: default `SNAPSHOT_GR` to `workspace/snapshots/<KEY>/<commit>` when the env var is not set.

**Acceptance**
```
python -m scripts.snapshot_repo --repo GR
pytest -q            # test_answer_keys now RUNS and passes: the notation reproduces the real code
python -m scripts.extract_code_facts --repo GR --path python/gilded_rose.py | head -60
```

---

## M3: Test harness and evidence check

```
Implement milestone M3 from docs/BUILD_PLAN.md: scripts/harness.py and scripts/check_evidence.py
(gates E1–E7 from skills/evidence-grounding.md). Use scripts/notation.py unchanged. Write the tests
listed. Stop when the acceptance criteria pass.
```

**Build: `scripts/harness.py`**
- `load_adapter_meta(path) -> {REPO_KEY, INPUTS, OUTPUTS, DOMAIN}`, read without running the code under test.
- `run_cases(adapter_path, snapshot_root, cases) -> list[dict]`:
  - start a subprocess `python -I -c <worker>` that loads the adapter, calls `load(snapshot_root)`, reads a JSON list of cases from stdin and writes a JSON list of outputs
  - batches of ≤ 500 cases, 20 s timeout per batch
  - an exception inside `run_case` becomes `{"__error__": "<Type>: <msg>"}`
  - results are cached in memory per (adapter, snapshot, case)
- `build_cases(card, meta, facts, agent_vectors) -> list[dict]`:
  - start from the agent's vectors
  - add the full product of `DOMAIN`; if that is over 2,000 cases, use a `random.Random(0)` sample of 2,000
  - extend each numeric input's values with every numeric constant c in the card's span, plus c−1 and c+1
  - remove duplicates and keep a stable order

**Build: `scripts/check_evidence.py`**
- `check_card(card, ctx) -> {"passed": bool, "gates": {E1..E7: {"passed", "messages"}}, "cases_checked", "mismatches": [≤ 5]}`.
- `ctx` holds the facts for the file, the snapshot root, adapter meta and path, and a card registry (the other drafts from the same extraction, keyed by `draft_ref`, plus Store cards by `id`) for `depends_on`.
- E1–E7 exactly as in `skills/evidence-grounding.md`. For E7:
  - evaluate with `notation.Evaluator` (dependencies first)
  - skip cases where `applies_when` is false
  - compare only the outputs that are in adapter `OUTPUTS`: equality for ints and strings; relative tolerance 1e-9 for floats; `None` compares equal to `None`
  - invariants must hold on every case
  - a card with no observable outputs and no invariant: E7 passes with the message "unobservable: verified through dependents"
- Fill in the agent's `test_vectors[].observed / notation_result / passed`.
- `check_extraction(cards, dispositions, facts, ctx)`: runs `check_card` on every card and also checks dispositions: exactly one per candidate ID in the facts, and the referenced `card_ref`s exist.

- Route `tests/test_answer_keys.py` through `harness.run_cases` (subprocess, 20 s timeout) instead of loading the adapter in-process.

**Tests (`tests/test_evidence.py`)**
- Build valid draft cards from the GR answer key **inside the test** (minimal fields), and confirm all gates pass. (Only `tests/` and `scripts/evaluate_run.py` may read `answer-keys/`.)
- Planted faults, each caught by the right gate:
  - lines outside the symbol → E2
  - a non-existent candidate → E3
  - an unknown name in logic → E4
  - a `depends_on` cycle → E5
  - a vector with an unknown input → E6
  - `sell_in <= 5` changed to `sell_in < 5` → E7 with mismatches listed
- A missing disposition is reported.

**Acceptance**
```
pytest -q && ruff check .
pytest -v tests/test_evidence.py              # the demo: answer-key-derived cards pass every gate; planted faults are caught
```

---

## M4: LLM client, extractor agent, Loop A

```
Implement milestone M4 from docs/BUILD_PLAN.md: scripts/llm_client.py, scripts/prompts.py and
scripts/build_run.py, following agents/build-orchestrator.md step by step. The answer key must never
reach a prompt. Record LLM fixtures for one GR run so tests replay offline. Stop after one real run
on GR batch 1 and show me run.json, coverage.md and three generated card sections.
```

**Build: `scripts/llm_client.py`**
- `call_tool(system, user, tool_name, tool_schema, model, max_tokens) -> (tool_input: dict, usage: dict)`.
- `AnthropicClient`: Anthropic Python SDK `messages.create(model=…, max_tokens=…, temperature=0, system=…, messages=[{"role": "user", "content": user}], tools=[{"name", "description", "input_schema"}], tool_choice={"type": "tool", "name": tool_name})`. Return the `tool_use` block's `input`. Retry twice on rate-limit or overloaded errors, with backoff (the SDK's `max_retries=2`). Models that reject `temperature` and a forced `tool_choice` (Claude 5 family, Opus 4.7/4.8) get `tool_choice={"type": "auto"}` and no `temperature`; the prompt names the tool (DECISIONS D33).
- `FakeClient`: key = sha256(system + user + tool_name)[:16]. Reads `tests/fixtures/llm/<key>.json`. With `LLM_RECORD=1` it calls the real client and saves the result. A missing fixture without recording raises a clear error.
- `HandoffClient` (**local mode, no API key**): writes `<HANDOFF_DIR>/<run_id>/request-<NNN>.md` and raises `HandoffPending(path)`. The request contains:
  - a one-line instruction: "Follow the instructions below exactly. Write ONLY a JSON object that matches the schema at the end to `response-<NNN>.json` in this folder. Don't open any other file."
  - the system text
  - the user text
  - the tool's input schema
  
  On the next call with the same key, it reads `response-<NNN>.json`, validates it against the tool schema (on failure it writes a new request that includes the validation errors), copies it to `tests/fixtures/llm/<key>.json` so tests can replay it, and returns it.
- Log every call to `runs/<run_id>/llm/<NNN>.json`: model, prompt_version, key, input and output tokens, latency. Don't log the API key.

**Build: `scripts/prompts.py`**
- `prompt_version()` = `"pv-" + sha256(agent file + every skill file in its frontmatter order + both schemas + examples)[:12]`.
- `extractor_system()`: the body of `agents/extractor-agent.md`, then each skill under a heading `## SKILL: <file>`, then the three golden examples as JSON.
- `extractor_user(bundle)`: one JSON document containing
  - `repo_key`, `commit`
  - `file` (`path`, `language`, `numbered_source`)
  - `facts`
  - `vocabulary` (adapter INPUTS, OUTPUTS, DOMAIN)
  - `frozen`, `feedback`
  - `retry` (null, or the failing gates and mismatches)
  - a final line: `"Call submit_extraction exactly once."`
- A unit test asserts that no answer-key text (rule names, keys or anchor-line lists) appears in any prompt built for GR.

**Build: `scripts/build_run.py --repo GR --batch 1 [--mode normal|stability]` and `--resume <run_id>`**
- Exactly the 12 steps in `agents/build-orchestrator.md`, in order, one file at a time in sorted order, with one retry per file for failing cards.
  The one retry is shared: it is used for card schema errors, failing evidence gates and disposition problems alike, and the retry prompt carries all of them. Cards that still fail are saved with status `evidence_failed` and don't go to review.
- Files with **zero candidates** skip the agent: no LLM call and no dispositions needed. Candidates settled in code (an `if __name__ == "__main__":` guard → `not_a_rule`, `test_or_fixture`) are disposed of before the agent and left out of its facts; a file with only settled candidates skips the agent too (DECISIONS D39).
- On `HandoffPending`: save progress in `run.json` (status `waiting_for_handoff`, plus the request path), print the exact next step, and exit 0. `--resume` continues from the saved step and never redoes finished files.
- Fill the system fields (commit, repo_key, language, span_hash from facts lines) before the evidence check.
- Write all artifacts through `store_manager`. Exit code 0 on `completed` or `completed_with_failures`.

**Tests (`tests/test_build_run.py`, `LLM_PROVIDER=fake`)**
- Replaying the recorded GR fixtures produces the same card count, IDs and statuses every time, and coverage is 100%.

**Acceptance** (local mode first; see `docs/LOCAL_SETUP.md` step 6)
```
LLM_PROVIDER=handoff python -m scripts.build_run --repo GR --batch 1     # stops at request-001.md
# answer each request in a separate Claude Code window, then:
LLM_PROVIDER=handoff python -m scripts.build_run --resume GR-run-001      # repeat until completed
# later, with an API key: LLM_PROVIDER=anthropic python -m scripts.build_run --repo GR --batch 1
cat store/runs/GR/GR-run-001/run.json && sed -n 1,80p store/generated/GR/coverage.md
LLM_PROVIDER=fake pytest -q tests/test_build_run.py
```

---

## M5: Evaluation

```
Implement milestone M5 from docs/BUILD_PLAN.md: scripts/evaluate_run.py with the metrics in
ARCHITECTURE section 13, including stability between two runs. Stop and show the metrics table
for GR-run-001 and a stability comparison of two stability-mode runs.
```

**Build**
- `evaluate(repo_key, run_id, answer_key=None) -> metrics`:
  - coverage
  - evidence pass rate (first try, and after retry)
  - per card type counts
  - tokens and time
  - with an answer key:
    - a card **matches** a key rule when they share a path and the card's `source.lines` include ≥ 1 of the key rule's `anchor_lines`
    - recall = matched key rules ÷ key rules
    - precision = cards matching ≥ 1 key rule ÷ cards
    - list the unmatched key rules, and the cards that only touch `not_rules` lines
    - granularity flags as defined in ARCHITECTURE §13
- `compare(run_a, run_b)`: stability = cards with equal `binding_key` and `type` ÷ union of binding keys, plus a list of the differences.
- Write `runs/<id>/metrics.json` and print a table. CLI: `--repo GR --run GR-run-001`, and `--compare A B`.
- Also (DECISIONS D40–D43): LLM requests counted including schema-rejected handoff requests; two stricter
  matching readings next to the plan's (covered candidates; one-to-one by Jaccard); the repo's
  `evaluation_note` (config) printed as a caveat; `build_run` writes `metrics.json` at step 11.

**Acceptance**
```
python -m scripts.evaluate_run --repo GR --run GR-run-001
python -m scripts.build_run --repo GR --batch 1 --mode stability   # twice
python -m scripts.evaluate_run --repo GR --compare GR-run-002 GR-run-003
```

**Results (2026-12-14)**

**Status: calibration done (DECISIONS D53).** D49 is pending confirmation by runs 007 and 008.

GR-run-001 (normal run, prompt `pv-041d67693d8b`) had 26 candidates, 8 cards, 100% coverage and 8/8 evidence on the first try. Its cards' predictions equal the real code on 660/660 inputs for both outputs.

Runs 004, 005 and 006 are stability runs on one prompt (`pv-75d4ec5db1a0`: D45, D46, D47, D48). Run 005 was started by accident before 004 was resumed and is kept as a third sample. They were compared pairwise (004/005, 004/006, 005/006) on the 660 common inputs:

| Exit criterion | Result |
|---|---|
| 660/660 prediction agreement between every pair | **pass**: 660/660 on `new_quality` and on `new_sell_in`, in all three pairs |
| First-try evidence ≥ 7 of 8 | **pass**: 004 10/10, 005 8/8, 006 8/8 |
| Same card count | **fail**: 004 made 10 cards, 005 and 006 made 8 each |
| Every card matched by D48 identity | **fail**: 004 vs 005 and 004 vs 006 match all 8 cards of the 8-card run, but leave 004's d3 and d6 unmatched. 005 vs 006 matches 8/8 (4 by binding key, 4 by behaviour), and all 8 pairs agree at 1.0 |

Each run's own predictions also equal the real code on 660/660 inputs.

Both failures come from one cause: run 004 made cards for two intermediate values, a "past the sell-by date" flag and a "quality after the daily increase" partial result. Runs 005 and 006 compute those values inside their category cards. By behaviour, each category card of 005 and 006 equals one 004 card plus these intermediates, at agreement 1.0. D49 (`skills/rule-discovery.md` 1.2.0) makes intermediates `define`s, not cards. The split and merge measurement is `evaluate_run.lineage` (D50); it is not wired into the Store.

---

## M6: Fossils Studio API

```
Implement milestone M6 from docs/BUILD_PLAN.md: the FastAPI backend in studio/api with mock login
and role checks, exactly the endpoints in ARCHITECTURE section 11. All writes go through
store_manager. Write the tests listed. Stop when they pass and show me /docs.
```

**Build**
- `studio/api/main.py`, `auth.py`, and routers `runner.py`, `review.py`, `catalog.py`, `ask.py` (Ask returns 501 until M9).
- **Mock login:** `POST /api/login {username}` checks `config/users.yaml` and returns a random token held in memory. `Depends(require_role("runner"))` and similar. `general` sees only approved cards.
- **Runs:** start in a background thread; status comes from `run.json` (the UI polls every 2 s). Only one active run per repo (409 otherwise).
- **Extra endpoints:** `GET /api/users` (public; feeds the login screen). `POST /api/notation/check {logic, vocabulary_repo}` returns `{problems, rendered}`, for the SME logic editor. A missed rule is flagged with `POST /api/candidates/flag {candidate_id, notes}`.
- **Reviews:** `approve_with_edits` runs `check_evidence` on the edited card and refuses if it fails (422 with the gate messages).
- CORS for `http://localhost:5173`.

**Tests (`tests/test_api.py`, FastAPI TestClient, fake LLM, temporary store)**
- Each role can reach its own endpoints and gets 403 on the others.
- A runner can register GR and start a run that completes.
- An SME can approve and reject (a reject without tags gives 422).
- A general user can't see an `in_review` card.

---

## M7: Fossils Studio web (Runner + SME Reviewer)

```
Implement milestone M7 from docs/BUILD_PLAN.md: the React + TypeScript app in studio/web with the
login page, Runner screens and SME Reviewer screens described below. Use the API from M6 only.
Stop and give me a step-by-step manual test script.
```

**Build**
- Vite + React 18 + TypeScript, React Router, TanStack Query. An API client with a bearer token. The token lives in memory with `sessionStorage` as a fallback.
- **Login:** three cards (Runner, SME Reviewer, General) from `/api/users`. Each role lands on its home page. A route guard blocks other roles.
- **Runner**
  - Repos list: key, name, commit, files, last run status, coverage badge.
  - Register-repo form.
  - Repo page: manifest files and batches, "Snapshot" and "Start run (batch N)" buttons, runs table.
  - Run page: a stage timeline (snapshot, facts, extract per file, evidence, save, regenerate, metrics) with statuses and timings, counts, token totals, an `evidence_failed` list with gate messages, and a metrics panel (precision and recall shown only if an answer key exists).
- **SME Reviewer**
  - Queue grouped by file.
  - **Card review page:**
    - left: the card as an editable form, laid out like the generated `rules.md` section
    - right: the code (`/api/code`) with `source.lines` highlighted and candidate lines marked
    - below: the vectors table (inputs, observed, notation result, pass/fail)
    - logic editor with live `/api/notation/check` and a rendered preview
    - action bar: Approve · Approve with edits · Reject, with multi-select tags from the schema enum and a notes field
  - "Not a rule" list per file, with a "Flag as missed rule" button.
- Plain CSS modules, accessible labels, no UI kit.

---

## M8: Run n+1 feedback loop

```
Implement milestone M8 from docs/BUILD_PLAN.md: feed frozen cards and SME feedback into the next
run. Prove it with the scenario below and show me the before/after.
```

**Build**
- `build_run` calls `store_manager.frozen_and_feedback(repo, path)` for each file and passes the result to the agent.
- Candidates covered by frozen cards are pre-filled as `covered_by_frozen` before the agent call. The agent still sees them in the facts.
- Redrafts keep their ID through binding key or `redraft_of`. Frozen card files must stay byte-identical.
- Run batch 2 (`python/texttest_fixture.py`, a demo script) for GR for the first time: `python -m scripts.build_run --repo GR --batch 2`. Its candidates are expected to be settled or disposed of as `not_a_rule` (`test_or_fixture`), and the batch-1 cards must stay unchanged.
- Also (DECISIONS D48, D50): IDs are matched by binding key, then by behaviour (D48, built in M5). Split and merge lineage (D50) is built here: a draft that equals a group of existing cards is linked as "merged from" or "split into", using `evaluate_run.lineage_from_tables` moved to `scripts/behaviour.py`.

**Scenario (also an automated test with fake fixtures)**
1. Run 1, then approve 2 cards, reject 1 tagged `wrong_logic` with notes, and flag one dismissed candidate as `missed_rule`.
2. Run 2. The rejected card returns `in_review` with the **same ID** and a new version. The approved cards are unchanged. A new card covers the flagged candidate.
3. The SME correction rate in the metrics updates.

---

## M9: General login: catalog, graph, Ask

```
Implement milestone M9 from docs/BUILD_PLAN.md: the General screens and the Explain agent behind
POST /api/ask. Answers may cite only provided cards. Stop and show me the four example questions
with their answers.
```

**Build**
- **Catalog:** search box (FTS) and filters (repo, type), approved cards only. The rule page renders the card's section from `rules.md` (`react-markdown`), plus a mini graph of its neighbours and its version history.
- **Graph page:** the `@xyflow/react` dependency graph from `/api/graph`, coloured by rule type. Clicking a node opens the rule page.
- **Ask:**
  - Python: FTS top 8 approved cards plus their one-step neighbours, then the Explain agent (`agents/explain-agent.md` + skills) through `llm_client`, then **remove any citation not in the provided set** and set `flagged: true` if anything was removed.
  - UI: a chat panel; citations are links to rule pages; a "Not covered by approved rules" banner when `covered` is false.
  - **Local mode** (`LLM_PROVIDER=handoff` or no API key): `/api/ask` returns `{"mode": "search_only", "cards": [...]}`, and the UI shows the matching approved cards under "Answer needs an AI provider; matching rules:".

**Acceptance (GR, after its cards are approved)**
1. "What happens to an ordinary item's quality after its sell-by date?" The answer cites the relevant card.
2. "Which rules would be affected if the quality cap changed?" The answer cites the cap invariant and the cards that use the cap.
3. "Is Sulfuras ever sold?" The answer cites the card.
4. "What is the sales-tax rate?" The answer has `covered: false`.

---

## M10 (stretch): Policy trace

```
Implement milestone M10 from docs/BUILD_PLAN.md.
```

- Add `agents/policy-agent.md`. It maps each clause of the repo's `policy_docs` (`GildedRoseRequirements.md`) to approved cards, with a status: Aligned, ImplementedDifferently, NotImplemented or Undocumented.
- Store the result in `store/generated/GR/policy-trace.md` and show it on the General login's rule pages.
- Score it against `policy_trace` in the answer key, by `evaluate_run.py` only. The "Conjured items" clause should come out as NotImplemented.
- Later, a second repo (for example the Theatrical Players kata) is added through `config/repos.yaml` with its own adapter and answer key, **without changing any skill or agent file**, to show that the approach generalises.

---

## Planned spikes (not scheduled as milestones)

Design or exploration work. Each spike gets a decision in `docs/DECISIONS.md` before anything is built.

**(a) GoRules JDM as the cards' executable format.** Find out whether a card's `logic` can be expressed as, or exported to, a GoRules JSON Decision Model and run by its engine. The result must match `scripts/notation.py` on the adapter's input grid (the D44 behaviour match). Output: a decision on whether JDM replaces the notation, is offered as an export, or is dropped.

**(b) Next repo: unseen code, plus a Java extractor.** Run Loop A on a repository the model is unlikely to have seen, so the scores are no longer an upper bound (unlike GR, D53). Add a Java facts extractor based on tree-sitter, producing the same facts format as `extract_code_facts.py`. The skills and agent files don't change (CLAUDE.md rule 6).

**(c) Legacy context layer (design only).** Design work, not built:
- a system graph whose edges carry a resolved true/false value with a reason;
- multiple sources per card, each keeping its own `commit` and `span_hash`;
- a fixed list of evidence levels: `executed`, `harnessed`, `cited`;
- `asserted_by` on governance fields;
- a gate that every node a card cites exists in the graph.

The Extraction engineer owns the schema (v0); how this proposal feeds into it is still to be agreed.

Design material: [`docs/design/legacy-context/`](design/legacy-context/) (design note, example graph and card, prototype gate `check_graph_refs.py`). It is a proposal from the Dec 14 team review and is not implemented (DECISIONS D54). In the team plan, the Extraction engineer's Rule Card schema v0 is canonical, and this folder is input to it. The note suggests an order, smallest slice first.

---

## Review checklist after every milestone
- [ ] Acceptance commands run, with their output shown
- [ ] `pytest -q` and `ruff check .` pass
- [ ] No writes to `store/` outside `store_manager.py`
- [ ] No answer-key content in prompts, skills, agents or fixtures
- [ ] CLAUDE.md commands list updated; decisions logged in `docs/DECISIONS.md`
- [ ] Committed as `M<n>: <summary>`
