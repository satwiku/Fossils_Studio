# Rules Hub: Architecture, Iteration 1

**Status:** v0 for discussion · **Scope:** Loop A (extraction), the Store, Fossils Studio, Explain · **Out of scope:** Loop B (PR guard), rules engines, Phases 2–3

> **One exception:** the disbursement routing flow on branch `disbursement_flow` uses a rules engine (GoRules ZEN). See [`docs/disbursement/PLAN.md`](disbursement/PLAN.md) and DECISIONS D55.

![Architecture v1: the extraction pipeline and the disbursement decision service](architecture-v1.png)

*v1, Dec 22, 2026: the extraction pipeline (left), the disbursement decision service (right), and where they meet at DF5. Source: [`architecture-v1.svg`](architecture-v1.svg).*

<details><summary>Original v0 design picture (Dec 9, 2026, iteration 1 only)</summary>

![Iteration 1 architecture, v0](architecture-iteration1.png)

</details>

---

## 1. Purpose

Rules Hub turns business logic buried in code into **Rule Cards**: structured, verified descriptions that a business reader can understand and a machine can execute. Iteration 1 proves that we can do this **consistently** for a given repository, store the results in one place, have SMEs review them, and let anyone ask questions about them.

What "done" looks like for iteration 1:
1. A Runner registers a repo and starts a run in Fossils Studio.
2. The run produces draft Rule Cards that have passed an automatic evidence check against the real code.
3. An SME approves, edits or rejects each card. Rejected cards are fixed on the next run.
4. Anyone can search the approved rules, see how they connect, and ask questions with cited answers.
5. We can report coverage, accuracy (against a hand-written answer key), stability (same commit, two runs) and the SME correction rate.

## 2. Sample repository and folder layout

### Sample repository (one repo for iteration 1)
| Key | Repo | Why |
|---|---|---|
| **GR** | [Gilded Rose kata](https://github.com/emilybache/GildedRose-Refactoring-Kata), `python/`, commit `d6407909` | Small legacy-style code: business rules buried in nested `if`s, just like our real problem. Comes with a written requirements doc (a stand-in for policy). The same program exists in **Java, COBOL, PL/SQL and SQL**, our real stacks, for later iterations. MIT licence. |

- **In scope:** 6 Python files, sorted by path, batch size 5. Batch 1 holds `gilded_rose.py` (all the business logic) and four test files. Batch 2 holds `texttest_fixture.py` (a demo).
- **Adapter and answer key:** both are hand-written. The answer key was checked by running every answer-key rule against the real code on all 660 combinations of sample inputs (`tests/test_answer_keys.py`), with zero mismatches.

### Folder layout (the Product lead's layout, plus what's needed to run it)
```
agents/       build-orchestrator.md · extractor-agent.md · explain-agent.md
skills/       rule-card-schema.md (+ schemas/*.json) · evidence-grounding.md · sme-feedback-loop.md
              citation-protocol.md · rule-discovery.md (added) · rule-notation.md (added)
              examples/ (golden cards from other domains)
scripts/      snapshot_repo.py · extract_code_facts.py · check_evidence.py · store_manager.py
              notation.py (provided) · harness.py · build_run.py · llm_client.py · prompts.py
              evaluate_run.py · behaviour.py · settings.py · jsonio.py · schema_tools.py (added)
store/        cards/ · generated/ (Product lead) · repos/ · reviews/ · runs/ (added); its own git repo
adapters/     gilded_rose.py        answer-keys/  gilded-rose.yaml · disbursement-golden.json (evaluation only)
config/       repos.yaml · users.yaml
studio/       api/ (FastAPI) · web/ (React + TypeScript): Fossils Studio
parked/       agents/ guard-orchestrator.md · alignment-agent.md; skills/ alignment-rubric.md ·
              pr-report-template.md; scripts/ impact_filter.py · deterministic_guard.py  (PARKED: Loop B)
tests/  docs/  workspace/ (snapshots, gitignored)
```
Agents are the purple (judgment) nodes, scripts are the grey (deterministic) nodes, and skills are the shared rules that agents reference. `build-orchestrator.md` describes Loop A; `scripts/build_run.py` executes it in Python so that every run follows the same steps in the same order.

## 3. The big picture

```mermaid
flowchart LR
  subgraph Studio ["Fossils Studio (one UI, three logins)"]
    RUN["Runner"]
    SME["SME Reviewer"]
    GEN["General"]
  end
  subgraph LoopA ["Loop A · Build (scripts/build_run.py)"]
    SNAP["snapshot_repo.py"] --> FACTS["extract_code_facts.py<br/>AST, no AI"]
    FACTS --> EXT["Extractor agent<br/>(LLM)"]
    SK[("skills/*.md<br/>agents/*.md")] -.instructions.-> EXT
    EXT --> EVI["check_evidence.py<br/>+ adapter runs real code"]
    EVI -- "fails: retry once" --> EXT
  end
  EVI --> SM["store_manager.py<br/>(only writer)"]
  SM --> STORE[("Store<br/>cards · reviews · runs<br/>git history")]
  STORE --> GENV["generated/<br/>rules.md · coverage.md<br/>graph.json · search.sqlite"]
  RUN -- "register repo, start run" --> SNAP
  SME -- "approve · edit · reject" --> SM
  STORE -- "rejected + tags = run n+1 input" --> EXT
  GENV --> EXP["Explain agent<br/>(LLM)"]
  GEN -- "search · graph · ask" --> GENV
  GEN -- ask --> EXP
```

### Components

| # | Component | Kind | File | In → Out |
|---|---|---|---|---|
| 1 | Snapshot | script | `scripts/snapshot_repo.py` | repo URL + commit → `workspace/snapshots/<KEY>/<commit>/` + manifest |
| 2 | Code facts | script (AST) | `scripts/extract_code_facts.py` | source file → `facts.json` (symbols, candidates, constants) |
| 3 | Skills | instructions | `skills/*.md` + `skills/examples/` | shared standards the agents follow |
| 4 | Extractor agent | LLM | `agents/extractor-agent.md` | code + facts + vocabulary + feedback → draft cards + dispositions |
| 5 | LLM client | script | `scripts/llm_client.py` | one interface; `anthropic` or `fake` (replays fixtures) |
| 6 | Build orchestrator | script | `scripts/build_run.py` (doc: `agents/build-orchestrator.md`) | runs Loop A in a fixed order |
| 7 | Notation | script | `scripts/notation.py` (provided) | parse, validate, evaluate and render card logic |
| 8 | Test harness | script | `scripts/harness.py` | runs the adapter in a subprocess → observed outputs |
| 9 | Evidence check | script | `scripts/check_evidence.py` | draft card → pass/fail per check E1–E7 |
| 10 | Store manager | script | `scripts/store_manager.py` | the only writer: IDs, versions, statuses, git commits, regenerate |
| 11 | Evaluation | script | `scripts/evaluate_run.py` | run (+ answer key) → `metrics.json` |
| 12 | Studio API | FastAPI | `studio/api/` | REST for the three logins |
| 13 | Studio web | React + TS | `studio/web/` | Runner, SME Reviewer and General screens |
| 14 | Explain agent | LLM | `agents/explain-agent.md` | question + approved cards → cited answer |

The boundary is strict: **purple work (judgment) is LLM; everything that can be checked is Python.** The LLM never decides what exists in the code (the AST does), never assigns IDs (the Store does), and never grades itself (the evidence check runs the real code).

## 4. One run, end to end

```mermaid
sequenceDiagram
  participant R as Runner (Studio)
  participant B as build_run.py
  participant F as extract_code_facts.py
  participant A as Extractor agent
  participant E as check_evidence.py
  participant H as harness + adapter
  participant S as store_manager.py
  R->>B: start run (repo GR, batch 1)
  B->>S: start_run → run_id
  B->>F: facts for each file (sorted)
  B->>S: frozen cards + feedback for each file
  loop each file
    B->>A: numbered source, facts, vocabulary, frozen, feedback
    A-->>B: submit_extraction (cards + dispositions)
    B->>E: check each draft
    E->>H: run real code on vectors
    H-->>E: observed outputs
    E-->>B: pass / fail + mismatches
    opt any card failed
      B->>A: failures (retry once)
      A-->>B: corrected cards
      B->>E: check again
    end
    B->>S: save_drafts (IDs, statuses, dispositions) + git commit
  end
  B->>S: regenerate views
  B->>S: finish_run + metrics
```

## 5. Code facts (the AST step)

Python's `ast` module turns each file into a tree without running it, the same approach used in the AI Twin work. The extractor gets **facts**, not guesses.

| AST node | Becomes |
|---|---|
| `FunctionDef`, `ClassDef` | a **symbol**: qualified name (`Class.method`), line range, `span_hash`, parameters, calls |
| `If` / `While` test, `IfExp` test, `BoolOp`, `Compare` | a **condition** candidate |
| `Assign` / `AugAssign` / `Return` whose value has arithmetic or a conditional | a **calculation** candidate |
| `Raise`, `Try` handlers | an **exception** candidate |
| `Subscript` on a dict or constant table | a **lookup** candidate |
| module-level `dict` / `list` / `set` literals | a **constant_table** candidate |
| numeric and string `Constant`s inside a symbol | **constants** (parameter candidates and test boundaries) |

One candidate per (symbol, line), with a list of kinds. Candidate ID: `<path>:<symbol>:<line>`, for example `python/gilded_rose.py:GildedRose.update_quality:10`.

```json
{
  "path": "python/gilded_rose.py", "language": "python", "file_sha256": "…", "line_count": 46,
  "symbols": [{"name": "GildedRose.update_quality", "kind": "method", "lines": {"start": 8, "end": 36},
               "span_hash": "sha256:…", "params": ["self"], "calls": []}],
  "candidates": [{"id": "python/gilded_rose.py:GildedRose.update_quality:10", "symbol": "GildedRose.update_quality",
                  "line": 10, "kinds": ["condition"], "code": "if item.name != \"Aged Brie\" and …",
                  "names": ["item.name"], "constants": ["Aged Brie", "Backstage passes to a TAFKAL80ETC concert"]}],
  "constants": [{"value": 50, "line": 15, "symbol": "GildedRose.update_quality"}]
}
```

**Later stacks:** a Java, COBOL or PL/SQL parser writes **the same facts format**. Nothing downstream changes.

## 6. The Rule Card

Contract: `skills/schemas/rule-card.schema.json`. Field-by-field guide: `skills/rule-card-schema.md`. Examples: `skills/examples/`.

| Group | Fields |
|---|---|
| Identity | `id`, `draft_ref`, `version`, `status`, `name`, `type` (7 types) |
| Meaning | `statement`, `inputs[]`, `outputs[]` (business name, term, type, unit) |
| Logic | `logic` in rule notation (section 7) |
| Variability | `parameters[]` (class, value, where it lives), `exceptions[]` (what the code does today) |
| Links | `depends_on[]` (the graph is generated from these), `covers_candidates[]` |
| Evidence | `source{repo_key, commit, path, symbol, lines, span_hash, language}`, `binding_key`, `test_vectors[]`, `evidence` |
| Trail | `provenance` (run, model, prompt version), `review`, `history`, `notes` |

### IDs, versions, matching
- `id` = `<KEY>-R<NNN>`, assigned by store_manager on first save and never reused.
- `binding_key` = `path::symbol::<first 12 hex of span_hash>::<coverage hash>`. The coverage hash is the first 8 hex of sha256 over the covered candidates' line offsets from `source.lines.start` (sorted, de-duplicated, decimal, joined by `,`; for example lines 12 and 15 in a card starting at 10 hash `"2,5"`). It tells apart different rules written over the same lines. Same binding key on a later run means the same ID, so a rule keeps its ID across runs. If several stored cards share a key, the one with the same type, then the same name, then the lowest ID is reused; `lint` reports duplicate keys.
- Versions: drafts `0.<run>.0`. First approval `1.0.0`. Wording edits are a minor bump; any change to logic, inputs or outputs is a major bump. Old versions live in the Store's git history and in `history[]`.

### Status lifecycle

`draft` is transient: it exists only between the agent's output and `save_drafts`, and is never stored. `save_drafts` writes `in_review` or `evidence_failed` directly.

```mermaid
stateDiagram-v2
  [*] --> draft: agent output (not stored)
  draft --> in_review: evidence passed (save_drafts)
  draft --> evidence_failed: failed twice (save_drafts)
  in_review --> approved: SME approves
  in_review --> approved_with_edits: SME edits, evidence re-passed
  in_review --> rejected: SME rejects (tags)
  rejected --> draft: next run redrafts (same id)
  evidence_failed --> draft: next run
  approved --> approved_with_edits: SME edits an approved card, evidence re-passed, version bump
  approved_with_edits --> approved_with_edits: further SME edit, evidence re-passed, version bump
  approved --> superseded: newer version approved
  approved_with_edits --> superseded
  approved --> retired: code removed
```

An SME may use `approve_with_edits` on a card that is already `approved` or `approved_with_edits`. The edited card must pass the evidence check again; the version bumps by the rules above (wording → minor, `logic`/`inputs`/`outputs` → major); the previous version stays in `history[]` and in the Store's git history.

## 7. Rule notation (predicates and formulas)

A small, safe subset of Python expression syntax using **business names** (the adapter's vocabulary). It is implemented in `scripts/notation.py` and specified in `skills/rule-notation.md`.

| Kind | Shape | Example (other domain) |
|---|---|---|
| `calculation` | `result: {output: expr}` | `pv := tv ÷ df_final` |
| `decision` | ordered `rules: [{when, then}] + otherwise`, `hit_policy: first \| unique` | credit hold: `WHEN exposure + order > limit × (1 + tol) AND NOT override THEN HOLD` |
| `classification` | a decision whose output is a category | `segment := 'premium' IF revenue ≥ 1M ELSE 'standard'` |
| `invariant` | `holds: predicate` over inputs and observed outputs | `new_balance ≥ −overdraft_limit OR new_balance = balance` |

Also: `applies_when` (scope), `define` (named intermediate values), `requires` (intended conditions, with `enforced: true/false`). Names visible: inputs, outputs of `depends_on` cards (evaluated first), defines and parameters. Invariants also see the observed outputs.

**Why this matters:** the notation is **executable**. The evidence check evaluates it on hundreds of input cases and compares it with the real code (gate E7). That is the automated form of "R09 + R10 → R11": composition through `depends_on`. People see a rendered form with × ÷ ≤ ≥ ≠ ∈ AND OR NOT. Later phases translate the stored expression into a rules engine's language.

## 8. Adapters and the test harness

An adapter (`adapters/<repo>.py`) is written once per repo by a person. It is the only code that knows how to call the code under test:

| Item | Purpose |
|---|---|
| `REPO_KEY` | prefix for rule IDs |
| `INPUTS`, `OUTPUTS` | the business vocabulary; the only names allowed in notation and vectors |
| `DOMAIN` | sample values per input, used to build test cases |
| `load(snapshot_root)` | import the code from the pinned snapshot |
| `run_case(inputs) → outputs` | run the real code once |

`harness.py` runs the adapter in a **subprocess** with a timeout, in batches, and caches results per run. Test cases for a card are:
- the agent's vectors,
- the full product of `DOMAIN` (or a seeded sample of 2,000 if larger), extended with each numeric constant in the card's span ±1,
- filtered to the card's `applies_when`.

## 9. Evidence check (gates E1–E7)

| Gate | Check |
|---|---|
| E1 | card validates against the schema |
| E2 | path in snapshot; symbol in facts; lines inside the symbol |
| E3 | `covers_candidates` exist and lie inside `source.lines` |
| E4 | notation parses; only allowed names used |
| E5 | `depends_on` resolves; no cycles |
| E6 | ≥ 3 vectors; inputs use vocabulary names and types |
| E7 | behaviour: the notation equals the real code on every case (floats: relative tolerance 1e-9); invariants hold. Outputs the adapter can't observe are marked "verified through dependents" |

Failures go back to the agent once, with up to 5 mismatching cases. A card that fails twice is saved as `evidence_failed`.

## 10. The Store

```
store/                                  ← its own git repo; one commit per card/review write (run artifacts ride along, see below)
  repos/<KEY>/manifest.json             repo, commit, scope, files + sha256, batches, next rule number
  cards/<KEY>/<KEY>-R001.json           current version of each card (any status)
  reviews/<KEY>.jsonl                   append-only: at, user, role, card id, version, action, tags, notes
  runs/<KEY>/<run_id>/
      run.json                          status, stages with timings, counts, tokens
      facts/<path>.json                 AST facts per file
      extraction/<path>.attempt<N>.json raw agent output
      llm/<NNN>.json                    each LLM call: model, prompt_version, token counts, latency
      evidence/<card_id>.json           gate results and mismatches
      dispositions.json                 every candidate → rule / not_a_rule / covered_by_frozen
      metrics.json
  generated/<KEY>/
      rules.md                          human view: index, dependency diagram, one section per card
      coverage.md                       every file and candidate with its disposition
      graph.json                        nodes = cards, edges = depends_on
      search.sqlite                     FTS5 index over cards
workspace/snapshots/<KEY>/<commit>/     code under test (outside the Store)
```

`store_manager.py` operations: `init_store`, `register_repo`, `start_run`, `save_run_artifact`, `save_drafts`, `record_review`, `get_card`, `list_cards`, `frozen_and_feedback`, `finish_run`, `lint`, `regenerate`. It enforces the status transitions, assigns IDs and versions, and takes a file lock for every write. Card and review writes make one git commit each. Run artifacts (`facts/`, `llm/`, `extraction/`, `evidence/`) are written without a commit of their own and are committed with that file's `save_drafts` commit or with the `finish_run` commit.

## 11. Fossils Studio

One web app, three logins (mock login in v0, chosen from `config/users.yaml`; real SSO later).

| Login | Can do | Screens |
|---|---|---|
| **Runner** | register repos, snapshot, start runs, view runs and metrics | Repos · Repo detail (manifest, batches) · Run detail (stage timeline, counts, failures, tokens, metrics) |
| **SME Reviewer** | review cards, flag missed rules | Review queue · Card review (editable card, code with highlighted lines, vectors table, approve / approve with edits / reject + tags + notes) · "Not a rule" list per file |
| **General** | read approved rules, ask questions | Catalog (search, filters) · Rule page · Dependency graph · Ask (cited answers) |

### API (FastAPI, all under `/api`, bearer token from mock login)

> **Disbursement flow (branch `disbursement_flow`):** the API built so far is under `/api/v1` (D62). Sign-in there is `POST /api/v1/auth/login` (a 24-hour JWT for a mock user), `GET /api/v1/auth/me` and `POST /api/v1/auth/refresh`; `GET /api/v1/auth/login` lists the users for the sign-in screen (D65). The UI is in `studio/web` (D67).

| Method and path | Role | Purpose |
|---|---|---|
| `GET /users` | public | mock users for the login screen (username, display, role) |
| `POST /login`, `GET /me` | all | mock login, current user |
| `GET /repos`, `POST /repos`, `POST /repos/{key}/snapshot` | runner | list, register, snapshot |
| `POST /runs`, `GET /runs?repo=`, `GET /runs/{id}` | runner | start (background task), list, status |
| `GET /runs/{id}/metrics` | runner | metrics |
| `GET /review/queue?repo=` | sme | cards `in_review` |
| `GET /cards/{id}` | all (general: approved only) | card + evidence + code span |
| `POST /cards/{id}/review` | sme | approve, approve_with_edits (re-check), reject |
| `GET /files/{key}/dispositions?path=` · `POST /candidates/flag` `{candidate_id, notes}` | sme | not-a-rule list, flag a missed rule (the ID is in the body because candidate IDs contain `/` and `:`) |
| `GET /cards?repo=&type=&status=&q=` | all | catalog and search |
| `GET /graph?repo=` · `GET /rules-md?repo=` | all | graph data, generated markdown |
| `GET /code?repo=&path=&start=&end=` | all | snapshot source lines |
| `POST /ask` | all | Explain agent |

## 12. Explain

1. Full-text search (`search.sqlite`) over approved cards, top 8.
2. Add their one-step graph neighbours.
3. Send them to the Explain agent (`agents/explain-agent.md` + `skills/citation-protocol.md`) and get back `{answer, citations, covered}`.
4. Python removes any citation that wasn't provided and flags the answer if it had to.

## 13. Measuring whether it works (`evaluate_run.py`)

| Metric | Definition | v0 target (to calibrate) |
|---|---|---|
| Coverage | candidates with a disposition ÷ all candidates | 100% |
| Evidence pass | cards passing E1–E7 ÷ cards (first try, and after retry) | ≥ 90% after retry |
| Recall | answer-key rules whose anchor lines are covered by ≥ 1 card ÷ answer-key rules | ≥ 75% |
| Precision | cards covering ≥ 1 answer-key anchor line ÷ cards | ≥ 75% |
| Granularity | cards matching > 1 key rule (too coarse); key rules split over > 2 cards (too fine) | report |
| Stability | two fresh runs on one commit: cards with equal `binding_key` and `type` ÷ union | ≥ 80% |
| SME correction rate | (edited + rejected) ÷ reviewed | falling run over run |

## 14. What makes it consistent

1. The AST decides what exists; every candidate must get a disposition.
2. A fixed vocabulary per repo (adapter) and fixed enums (types, exception classes, tags).
3. Schema-checked output (one tool call, forced and at temperature 0 where the model supports it; every answer is validated against the schema in code, DECISIONS D33), versioned prompts (`prompt_version` = hash of agent + skills + schema).
4. IDs from the Store, matched by binding key.
5. Behaviour checked against the real code, not against the AI's own reading.
6. Fixed processing order and seeded sampling.
7. Stability measured, not assumed.

## 15. Security and guardrails
- Public sample repos only until security approval for internal code and the enterprise LLM route.
- Code under test runs only in a subprocess with a timeout, from the pinned snapshot.
- The LLM provider is configured in `.env`; `llm_client.py` makes it swappable for an approved enterprise endpoint.
- Answer keys never reach an agent.

## 16. After iteration 1
- **Loop B (PR guard):** reuses facts, span hashes, cards and gates.
- **More repos:** add a second repo (for example the Theatrical Players kata) without changing any skill, to check that the approach generalises.
- **Other stacks:** Gilded Rose also exists in Java, COBOL, PL/SQL and SQL, so the same answer key can test new parsers and enable cross-language rule-family comparison.
- **Policy trace:** compare cards with `GildedRoseRequirements.md` (stretch milestone).
- **Phases 2–3:** parameters become configurable values; logic becomes the decision-service contract.
