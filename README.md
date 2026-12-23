# Fossils Studio · Rules Hub (iteration 1)

## At a glance

- **Rules Hub (iteration 1):** an extraction pipeline that reads a legacy repo and turns its business rules into verified Rule Cards. It is calibrated on Gilded Rose.
- **Disbursement decision service** (branch `disbursement_flow`): the procedure DISB-ROUTE-001 run as a GoRules model, behind a Decision API and a web UI. All 11 golden tests from the Business SME pass.
- **Where they meet (DF5):** the legacy disbursement code runs next to the model, so the Compare view shows real differences instead of the mock ones, and the model gets its Rule Cards, mapped card by card.

```mermaid
flowchart LR
    subgraph EXT["Extraction (Rules Hub)"]
        REPO["Legacy repo<br/>pinned commit"] --> FACTS["AST facts"] --> AGENT["Extractor agent"] --> GATES["Evidence gates<br/>E1–E7"] --> STORE[("Store<br/>Rule Cards")]
    end
    subgraph DEC["Decision service (disbursement)"]
        UI["UI<br/>studio/web"] -->|"/api via the Vite proxy"| API["Decision API<br/>studio/api"] --> ENGINE["Decision engine<br/>scripts/decision_engine.py"] --> MODEL["GoRules model<br/>decision/models/*.jdm.json"]
        API --> AUDIT["Audit log (demo)"]
        API --> TESTS["Boundary + golden tests"]
        API --> CMP["Legacy vs engine<br/>MOCK until DF5"]
    end
    PROC["Procedure<br/>DISB-ROUTE-001"] -.-> MODEL
    PROC -.-> GOLDEN["answer-keys/<br/>disbursement-golden.json"] -.-> TESTS
    STORE -.->|"DF5: Rule Cards for the model"| MODEL
```
Solid arrows are built; dotted ones are sources, or the step that joins the two halves.

**One decision, file by file**
1. `studio/web/src/pages/Decide.tsx`: the form builds the request and calls `api.decide`.
2. `studio/web/src/api.ts`: `POST /api/v1/decisions/disbursement-routing/evaluate`, with the session's token.
3. `studio/web/vite.config.ts`: the dev server passes `/api` on to the API (default `127.0.0.1:8000`).
4. `studio/api/main.py`: the FastAPI app, with the sign-in and disbursement routers.
5. `studio/api/auth.py`: `require_user` checks the token (401 if it is missing, expired or not valid).
6. `studio/api/disbursement.py`: `evaluate` hands the JSON body to the engine (a broken request gets a 422).
7. `scripts/decision_engine.py`, `decide`: `check_request` (the 11-field contract) → `data_check` (missing or unreadable facts, using `scripts/disbursement_assumptions.py`; any problem means Hold / HLD-DATA) → `evaluate_table` (ZEN runs the first-match table in the JDM) → `explain` (plain English).
8. `scripts/decision_audit.py`: `record` appends the decision to `workspace/audit/decisions.jsonl` (demo only).
9. The JSON response goes back to the Decide page: route, reason code, matched row, explanation, data problems, procedure and model versions.

**Folders**
```
agents/       the extractor and explain agents
skills/       domain-neutral instructions and schemas the agents follow
scripts/      deterministic Python: the extraction pipeline, the Store, evaluation, the decision engine and its tests
store/        the Store of Rule Cards (its own git repo; created at runtime, not tracked)
adapters/     the only code that runs the code under test
answer-keys/  expected answers, read only by evaluation and tests: the Gilded Rose key, the disbursement golden tests
config/       pinned repos and the mock sign-in users
decision/     the GoRules model, our boundary tests, the MOCK legacy results
studio/       Fossils Studio: api/ (FastAPI) and web/ (React + TypeScript)
docs/         context, architecture, plans, decisions; disbursement/ holds the procedure and its plan
tests/        pytest
parked/       Loop B design files, kept on record, not built
workspace/    snapshots, the demo audit log, screenshots (runtime, not tracked)
```

**Quick start**
```
python -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"
cp .env.example .env     # set STUDIO_JWT_SECRET to: python -c "import secrets; print(secrets.token_urlsafe(48))"
python -m studio.api.main                        # API on 127.0.0.1:8000
cd studio/web && npm install && npm run dev      # UI on http://localhost:5173 (in a second terminal)
pytest -q && ruff check .                        # backend tests
cd studio/web && npx playwright install chromium && npm run test:e2e   # end-to-end tests
```
More: [architecture picture](docs/architecture-v1.png) · [architecture](docs/ARCHITECTURE.md) · [disbursement plan](docs/disbursement/PLAN.md) · [API contract](docs/disbursement/api-contract-v0.md) · [decisions](docs/DECISIONS.md)

## Rules Hub

Rules Hub reads a code repository, extracts each business rule as a **Rule Card**, proves each card against the real code and stores it.
Later, SMEs will review the cards in Fossils Studio, and anyone will be able to ask questions and get answers that cite the cards.
The goal of iteration 1 is maturity Level 1, **Explainable**: we know what the rules are, where they live and what they affect (`docs/CONTEXT.md`).

Start with `CLAUDE.md`, then `docs/CONTEXT.md`, `docs/ARCHITECTURE.md` and `docs/BUILD_PLAN.md`.

## Architecture

```mermaid
flowchart LR
    REPO["Source repo<br/>pinned commit"] --> SNAP["snapshot_repo.py<br/>freeze the code"]
    SNAP --> FACTS["extract_code_facts.py<br/>AST: symbols, candidates, constants"]
    FACTS --> SETTLE["build_run.py<br/>settle obvious non-rules in code"]
    SETTLE --> AGENT["Extractor agent (LLM)<br/>cards + a decision for every candidate"]
    SKILLS["skills/ and agents/<br/>what a rule is, card format, notation"] -.-> AGENT
    ADAPTER["adapters/<br/>business vocabulary, how to run the code"] -.-> AGENT
    AGENT --> SCHEMA["schema_tools.py<br/>schema check, 1 retry"]
    SCHEMA --> GATES["check_evidence.py<br/>gates E1-E7<br/>E7 runs the real code"]
    ADAPTER -.-> GATES
    GATES -->|"fails twice"| FAILED["evidence_failed"]
    GATES -->|"passes"| STORE[("Store: store_manager.py<br/>own git repo, single writer<br/>Rule Cards, status, versions")]
    STORE --> VIEWS["store/generated<br/>rules.md, coverage.md,<br/>graph.json, search index"]
    STORE --> EVAL["evaluate_run.py<br/>answer key, stability,<br/>behaviour match"]
    KEY["answer-keys/"] -.-> EVAL
    STORE -.-> STUDIO["Fossils Studio card views (planned)<br/>Runner, SME Reviewer, General"]
    STUDIO -.-> EXPLAIN["Explain (planned)<br/>answers with citations"]
```

Solid arrows are built. Dotted lines are inputs, or parts that are planned. More detail: `docs/ARCHITECTURE.md`. The current picture: `docs/architecture-v1.png` (source: `docs/architecture-v1.svg`). The original v0 design picture: `docs/architecture-iteration1.png`.

- **Snapshot:** clones the repo at the pinned commit and records a hash for every file.
- **Facts:** parses each file's AST into symbols, decision points, formulas and constants ("candidates").
- **Settle:** handles obvious non-rules in code before any LLM call, such as an `if __name__ == "__main__":` guard (D39).
- **Extractor agent:** drafts cards and gives a disposition for every candidate (`rule`, `not_a_rule` or `covered_by_frozen`).
- **Schema check:** validates the answer against the JSON schemas.
- **Evidence gates E1–E7:** location, candidates, notation, dependencies, test vectors, and behaviour. E7 runs each card's logic against the real code through the adapter.
  - Each file gets one retry in total, covering schema, evidence and disposition problems.
  - Cards that still fail are saved with status `evidence_failed` and don't go to review.
- **Store:** the only writer. Each operation is atomic and makes one git commit inside `store/`. Card IDs persist across runs (D48).
- **Generated views:** rebuilt from the cards. Never edit them by hand.
- **Evaluation:** coverage, first-try evidence, recall and precision against the answer key, and stability between runs, by binding key and by behaviour on a common input grid.
- **Fossils Studio and Explain:** the card views and Explain are planned (M6–M9). Fossils Studio's disbursement views (sign-in, Compare, Decide, Rule, Checks, Graph) are built (DF3; see At a glance).

## Design rules

These come from the non-negotiable rules in `CLAUDE.md`.

- Approved Rule Cards in `store/cards/` are the single source of truth. `store/generated/` is rebuilt from them.
- Only `scripts/store_manager.py` writes to the Store.
- The agent never writes IDs, versions, hashes, commits, observed outputs or test results. Python fills them in.
- Only `scripts/evaluate_run.py`, `scripts/decision_tests.py` (the disbursement golden tests) and `tests/` read `answer-keys/`. Nothing from the answer key goes into a prompt, skill, agent file or fixture.
- Skills and agent files stay domain-neutral: no sample-repo names, items or rules.
- Code under test runs only through `adapters/`, in a subprocess with a 20-second timeout, from a pinned snapshot.

## Sample repo

Gilded Rose is the **calibration repo**, not the use case (D53). Its answer key is known and verified, so it proves the machinery end to end. It isn't representative of legacy bank code: it is small and well known, and it has none of the size, languages or cross-program flow of the real code.

- **Repo:** the [Gilded Rose Refactoring Kata](https://github.com/emilybache/GildedRose-Refactoring-Kata) (`emilybache/GildedRose-Refactoring-Kata`), `python/` folder. It is pinned at commit `d6407909c73b2ba61bfa7568af0d9bdce1902fd5`, key `GR`, in `config/repos.yaml`.
- **Batches:** batch 1 is `gilded_rose.py` plus four test files (all GR runs so far). Batch 2 is `texttest_fixture.py`, a demo script, which hasn't been run yet; it is held back for M8.
- **Why this repo:**
  - It is small, but its rules sit in nested branches with floors and caps.
  - Its behaviour can be checked completely through a two-output adapter (new quality, new days left).
  - The answer key's rules `GR-K01` to `GR-K08` were verified against the real code on all 660 sample input combinations (`tests/test_answer_keys.py`).
- **Caveat:** Gilded Rose is a well-known public kata that the model has very probably seen. All scores on it are an upper bound, not a measure of how the extractor does on unseen code.

## Status

**Built**

| Milestone | What | Status |
|---|---|---|
| M0 | Project skeleton, settings, JSON I/O | Done |
| M1 | Rule Card schema; Store with a single writer | Done |
| M2 | Repo snapshot; AST code facts and candidates | Done |
| M3 | Harness and evidence gates E1–E7 | Done |
| M4 | LLM client (handoff, anthropic, fake), prompts, build_run | Done |
| M5 | Evaluation: answer key, stability, behaviour match, D48 identity | Calibration done; D49 confirmation pending (runs 007/008) |

**Not built yet**

| Item | What | Status |
|---|---|---|
| M6 | Fossils Studio API with mock login (3 roles) | Sign-in for the 3 mock users built with the disbursement API (DF3); card endpoints next |
| M7 | Fossils Studio web app: Runner and SME Reviewer logins | Planned |
| M8 | Run n+1: frozen approved cards, batch 2, D50 split/merge lineage | Planned |
| M9 | General login: catalog, graph, Explain with citations | Planned |
| M10 | Stretch: policy trace (requirements doc vs approved cards) | Planned |
| Spike | GoRules JDM as the cards' executable format | Planned |
| Spike | Legacy context layer (design only): system graph, multi-source cards, evidence levels | Planned |
| Next repo | A repo the model hasn't seen; Java extractor (tree-sitter) | Planned |

**Disbursement flow** (branch `disbursement_flow`; plan in `docs/disbursement/PLAN.md`)

| Milestone | What | Status |
|---|---|---|
| DF1 | GoRules model and decision engine, 72 boundary tests | Approved |
| DF2 | Decision API, audit log (demo), MOCK comparison | Approved |
| DF3 | UI (Compare, Decide, Rule, Checks, Graph) and sign-in | Built, awaiting review |
| DF4 | Golden tests: 11/11 pass (83/83 with the boundary tests). The Business SME's answers to A1–A7 are still open | Part 1 built, awaiting review |
| DF5 | Divergence harness on the real legacy code; Rule Cards for the model | Planned |
| DF6 | Workflow (callback, overrides) and the GoRules verdict | Planned |

**Latest results**

- **GR-run-001:** 26 candidates, 8 cards, 100% coverage, 8/8 evidence on the first try. The cards' predictions equal the real code on 660/660 inputs.
- **Runs 004–006 (new prompt):** 660/660 prediction agreement in every pair, and 100% first-try evidence (10/10, 8/8, 8/8).
- **Identity:** in 005 vs 006, D48 matched all 8 cards (4 by binding key, 4 by behaviour). All 8 pairs agree at 1.0.
- **Open:** run 004 gave two intermediate values their own cards (10 cards against 8). D49 addresses this, and runs 007 and 008 are meant to confirm it (D53).

These are upper bounds: see the caveat under Sample repo. Full results are in `docs/BUILD_PLAN.md` (M5). Planned spikes are listed there too.

## Folder layout
```
agents/        LLM personas: extractor (drafts cards), explain (cited Q&A), build-orchestrator (Loop A procedure)
skills/        domain-neutral instructions and schemas the agents follow; examples/ holds golden cards
scripts/       deterministic Python: snapshot, AST facts, evidence checks, Store, runs, evaluation (each one is a CLI)
store/         the Store: cards, runs, reviews, generated views; its own git repo; created at runtime, not tracked
adapters/      the only code that calls the code under test (run in a subprocess)
answer-keys/   expected answers, read only by evaluation and tests: the Gilded Rose key, the disbursement golden tests
decision/      disbursement flow: the GoRules model, our boundary tests, the MOCK legacy results
studio/        Fossils Studio: api/ (FastAPI) and web/ (React + TypeScript)
config/        repos.yaml (pinned repos), users.yaml (mock logins)
docs/          context, architecture, build plan, local setup, decisions; history/
tests/         pytest; tests/fixtures/llm/ holds recorded LLM answers for replay
parked/        Loop B (PR guard): design files kept on record, not built in iteration 1
workspace/     runtime files: snapshots, the demo audit log, screenshots (not tracked)
```

## Setup
```
python -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"
cp .env.example .env              # LLM_PROVIDER=handoff by default: no API key needed
pytest -q && ruff check .
python -m scripts.store_manager init
python -m scripts.snapshot_repo --repo GR
```
More detail, including Windows, is in `docs/LOCAL_SETUP.md`. To start the disbursement API and UI, see Quick start under At a glance.

## Run
A GR run with the handoff provider:
```
python -m scripts.build_run --repo GR --batch 1                       # or: --mode stability (writes no cards)
```
The run stops at a request file in `HANDOFF_DIR` (default `~/fossils-handoff/<run>/request-NNN.md`) and prints the next step:
1. Open a new Claude Code window in that folder.
2. Ask it to answer the request into `response-NNN.json`.
3. Resume with `python -m scripts.build_run --resume <run-id>`.

Repeat until the run says `completed`.

## Evaluate
```
python -m scripts.evaluate_run --repo GR --run GR-run-001                # metrics, incl. answer-key scores
python -m scripts.evaluate_run --repo GR --compare GR-run-002 GR-run-003 # stability between two runs
```

## Where results live
- `store/cards/GR/`: the cards of normal runs. Stability runs write their cards to `store/runs/GR/<run>/cards/`.
- `store/runs/GR/<run>/`: everything a run produced:
  - `run.json`
  - `facts/`, `llm/`, `extraction/`, `checks/`, `evidence/`
  - `dispositions.json`
  - `metrics.json`
  - `compare-<run>.json`
- `store/generated/GR/`: `rules.md`, `coverage.md`, the graph and the search index. These are rebuilt from the cards; never edit them.
- `git -C store log --oneline`: one commit per Store operation.

## Decisions
All decisions, with dates and reasons, are in `docs/DECISIONS.md`. The ones that matter most:

- **D38:** the extractor's prompt ends with an output contract: a skeleton with the real file path, and "don't open any other file".
- **D39:** obvious non-rules, such as a `__main__` guard, are settled in code before the agent. A file with nothing else left skips the agent.
- **D45:** every test vector gives a value for every adapter input, even inputs the card doesn't read, because E7 runs the real code.
- **D46 / D49:** granularity:
  - outputs are computed by cards;
  - a change to an output shared by several cases gets its own card;
  - a classification gets its own Decision card;
  - an intermediate is a `define`, not a card.
- **D47:** `define` entries are evaluated in dependency order, so key order in JSON never changes a card's meaning. A cycle or an undefined name fails E4.
- **D48:** a draft gets its ID in this order:
  1. the same binding key;
  2. otherwise the same path, symbol and outputs, with behaviour agreement ≥ 0.99 on the input grid;
  3. otherwise a new card.
  
  Approved cards are matched by binding key only.
- **D50 (design, built in M8):** a draft whose behaviour equals a group of existing cards (a card plus the cards it depends on) is linked as "merged from" or "split into".

## Parked
Loop B, the developer PR guard, is parked, as decided at the Product lead's review on Dec 6 (D52). Its files are in `parked/` (`agents/`, `skills/`, `scripts/`); no code imports them and no prompt includes them.
