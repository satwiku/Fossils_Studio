# CLAUDE.md: Fossils Studio / Rules Hub (iteration 1)

Read this file, `docs/CONTEXT.md` and `docs/ARCHITECTURE.md` before any change. Build one milestone at a time from `docs/BUILD_PLAN.md`.

## What we are building
**Rules Hub** reads a code repository and produces **Rule Cards**: verified, machine-readable descriptions of the business rules hidden in the code. They are stored in one **Store**, reviewed by SMEs, and browsed and queried in **Fossils Studio**, one web UI with three logins (Runner, SME Reviewer, General).

**Iteration 1 scope:** Loop A (extraction), the Rule Card schema, the Store, Fossils Studio (three logins) and the Explain agent. **One exception, on branch `disbursement_flow`:** the disbursement routing flow (a GoRules rule model, a Python decision engine, then API and UI), planned in `docs/disbursement/PLAN.md` as milestones DF1–DF6 (DECISIONS D55). It doesn't change the extraction pipeline, skills or agents.
**Parked (don't implement):** Loop B / PR guard, kept under `parked/` with the same sub-layout: `parked/agents/guard-orchestrator.md`, `parked/agents/alignment-agent.md`, `parked/skills/alignment-rubric.md`, `parked/skills/pr-report-template.md`, `parked/scripts/impact_filter.py`, `parked/scripts/deterministic_guard.py`. They keep the agreed design on record; no code imports them and no prompt includes them.

**One sample repo:** Gilded Rose, Python version (key `GR`), pinned in `config/repos.yaml`.

## Folder layout (the Product lead's layout + the additions needed to run it)
```
agents/                     LLM personas and orchestrator docs
  build-orchestrator.md     Loop A procedure (executed by scripts/build_run.py)
  extractor-agent.md        drafts Rule Cards
  explain-agent.md          cited Q&A over approved cards
skills/                     reusable instructions and standards
  rule-card-schema.md       field guide   ── schemas/rule-card.schema.json, schemas/extraction-output.schema.json
  rule-discovery.md         (added) what counts as a rule; how big a card is
  rule-notation.md          (added) how logic is written so it can be executed
  evidence-grounding.md     binding cards to lines, hashes, test vectors
  sme-feedback-loop.md      fixed tags; how rejected cards feed the next run
  citation-protocol.md      citation rules for Explain
  examples/                 golden cards from OTHER domains
scripts/                    deterministic Python
  snapshot_repo.py  extract_code_facts.py  check_evidence.py  store_manager.py
  notation.py                (added, PROVIDED: keep its behaviour)
  harness.py  build_run.py  llm_client.py  prompts.py  evaluate_run.py  behaviour.py
  settings.py  jsonio.py  schema_tools.py                       (added)
store/                      single source of truth; created at runtime; its own git repo; gitignored here
  cards/  generated/        (Product lead) repos/  reviews/  runs/   (added)
adapters/gilded_rose.py     (added) the only code that calls the code under test
answer-keys/gilded-rose.yaml (added) evaluation only; disbursement-golden.json: the Business SME's golden tests (D68)
config/                     repos.yaml, users.yaml
decision/                   (disbursement flow) models/ the GoRules rule model (JDM); golden/ boundary_tests.yaml (ours; the Business SME's golden tests are in answer-keys/); compare/ legacy results (MOCK until DF5)
studio/api  studio/web      Fossils Studio (FastAPI + React/TypeScript)
tests/                      pytest; tests/fixtures/llm for recorded LLM responses
docs/                       CONTEXT, ARCHITECTURE, BUILD_PLAN, LOCAL_SETUP, DECISIONS; history/ (kickoff prompt); disbursement/ (procedure, PLAN, GoRules findings)
parked/                     Loop B (PARKED): agents/, skills/, scripts/ as in the agreed design
workspace/                  snapshots of the code under test (runtime, gitignored)
```

## Non-negotiable rules
1. **AI drafts; Python enforces.** LLM calls happen only in the extractor and explain agents. Everything else is deterministic Python: snapshots, AST facts, hashes, schema checks, running code, comparing results, IDs, versions, file writes, graph lint and metrics.
2. **`scripts/store_manager.py` is the only writer to `store/`.** Every write is atomic (temp file + rename) and takes `store/.lock`. Card and review writes make one git commit each inside `store/`, naming the operation, card IDs, user and role. Run artifacts (facts, LLM logs, extraction, evidence) are written without a commit of their own and are included in that file's `save_drafts` commit or in the `finish_run` commit.
3. **Approved Rule Cards in `store/cards/` are the single source of truth.** `store/generated/` is rebuilt from them and is never edited by hand.
4. **An agent never writes** IDs, versions, hashes, commits, observed outputs or test results.
5. **`answer-keys/` is read only by `scripts/evaluate_run.py`, `scripts/decision_tests.py` (the disbursement golden tests, D68) and by `tests/`.** Tests never reach an agent. Never put it, or anything derived from it, into a prompt, skill, agent file or LLM fixture.
6. **Skills and agent files stay domain-neutral.** No Gilded Rose names, items or rule content in `skills/` or `agents/`.
7. **Code under test runs only through `adapters/gilded_rose.py`,** in a subprocess with a 20-second timeout, from `workspace/snapshots/GR/<commit>/`.
8. **Deterministic order:** sorted paths and candidates, stable JSON (`sort_keys=True`, 2-space indent, trailing newline), temperature 0 only where the model supports it (models that reject sampling parameters get none, and `tool_choice` `auto` instead of a forced tool; DECISIONS D33), seeded sampling (`random.Random(0)`).
9. **Network:** only `git clone` of the configured repo and the LLM provider. Local mode (`LLM_PROVIDER=handoff`) needs no network after the clone.
10. **Secrets** come from `.env` (see `.env.example`). Never log or commit them.
11. **Never write team members' personal names in the repo.** Use the role labels in `docs/disbursement/PLAN.md` ("Roles"). `tests/test_no_personal_names.py` checks it (D69).

## Tech and conventions
- Python 3.11+: `jsonschema`, `pyyaml`, `anthropic`, `fastapi`, `uvicorn`, `pydantic`, `python-dotenv`, `zen-engine==2.1.8` (disbursement flow only); dev: `pytest`, `ruff`, `httpx`. Prefer the standard library (`ast`, `hashlib`, `sqlite3`, `subprocess`).
- Type hints on public functions. Every script is also a CLI: `python -m scripts.<name> --help`.
- `ruff check .` and `pytest -q` pass at the end of every milestone.
- LLM access only through `scripts/llm_client.py` (`LLM_PROVIDER=handoff|anthropic|fake`). **`handoff` is the default (local, no API key):** requests are written to `HANDOFF_DIR` and answered in a separate Claude Code window (see `docs/LOCAL_SETUP.md`). Tests use `fake` and never need network or a key.
- Frontend: React 18 + TypeScript + Vite, React Router, TanStack Query, `@xyflow/react`, `react-markdown`, `react-syntax-highlighter`, plain CSS modules.

## Commands (keep this list current)
```
python -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"
cp .env.example .env
pytest -q && ruff check .
python -m scripts.settings --repos                # show settings (API key shown only as set / not set)
python -m scripts.store_manager init                # create store/ (its own git repo)
python -m scripts.store_manager demo-seed           # DEMO cards from skills/examples; see store/generated/DEMO/rules.md
python -m scripts.store_manager list --repo GR      # also: show <id>, lint --repo GR, regenerate --repo GR
git -C store log --oneline                         # one commit per Store operation
python -m scripts.snapshot_repo --repo GR          # clone + pin; or: --from-folder workspace/sources/GildedRose-Refactoring-Kata
python -m scripts.extract_code_facts --repo GR --path python/gilded_rose.py   # JSON; --summary for a table
python -m scripts.harness --repo GR --meta            # adapter vocabulary; --case '{...}' runs the real code
pytest -v tests/test_evidence.py                      # evidence demo: answer-key cards pass E1–E7, faults caught
python -m scripts.check_evidence --repo GR --card draft.json   # or --extraction response.json
python -m scripts.build_run --repo GR --batch 1     # handoff: pauses at request-NNN.md, prints the next step
python -m scripts.build_run --resume GR-run-001     # after answering; repeat until completed
python -m scripts.prompts --version                 # extractor prompt version; --system prints the system prompt
LLM_PROVIDER=fake pytest -q tests/test_build_run.py  # Loop A offline on a tiny fake repo
python -m scripts.evaluate_run --repo GR --run GR-run-001        # metrics table; writes runs/<id>/metrics.json
python -m scripts.build_run --repo GR --batch 1 --mode stability  # stability run (writes no cards)
python -m scripts.evaluate_run --repo GR --compare GR-run-002 GR-run-003   # stability between two runs
python -m scripts.decision_engine --case '{...}'   # disbursement routing (DF1): route, reason code, row, explanation; --json; exit 2 on a request error
python -m scripts.disbursement_assumptions         # assumptions A1-A7 as JSON
pytest -q tests/test_decision_engine.py tests/test_disbursement_assumptions.py tests/test_routing_reference.py   # DF1
python -m scripts.decision_tests                  # disbursement boundary (ours) + golden tests (the Business SME's, answer-keys/disbursement-golden.json); summary; --json
python -m scripts.decision_compare                # legacy (MOCK until DF5) vs engine, case by case (--json)
python -m scripts.decision_audit --tail 5          # last decisions in workspace/audit/decisions.jsonl (demo-only)
pytest -q tests/test_model_mutations.py             # DF1 mutations
python -c "import secrets; print(secrets.token_urlsafe(48))"   # put it in .env as STUDIO_JWT_SECRET (sign-in, DF3)
python -m studio.api.main                         # API on 127.0.0.1:8000 (OpenAPI at /docs); --reload for development
uvicorn studio.api.main:app --host 127.0.0.1 --port 8000 --reload   # the same, through uvicorn
TOKEN=$(curl -s -X POST 127.0.0.1:8000/api/v1/auth/login -H 'Content-Type: application/json' -d '{"username":"runner1"}' | python -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
curl -s -X POST 127.0.0.1:8000/api/v1/decisions/disbursement-routing/evaluate -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{...}'
cd studio/web && npm install && npm run dev       # UI on http://localhost:5173 (start the API first; /api is passed on to it)
cd studio/web && npm run build                    # type-check + production build (studio/web/dist)
cd studio/web && npx playwright install chromium  # once: the browser for the end-to-end tests
cd studio/web && npm run test:e2e                 # Playwright: own API :8765 + built UI :4174; screenshots in workspace/screenshots/
pytest -q tests/test_api_auth.py tests/test_api_disbursement.py   # DF3 sign-in, DF2 API
```

## How to work
- One milestone at a time from `docs/BUILD_PLAN.md`. Before coding, restate its acceptance criteria. After coding, run them, show the output, update the commands above, and **stop** for review.
- If the plan is unclear or conflicts with this file, this file wins. If both are silent, choose the simplest option, record it in `docs/DECISIONS.md` (date, decision, reason), and continue.
- Never weaken a check to make a test pass. If an acceptance criterion looks wrong, say so and stop.
