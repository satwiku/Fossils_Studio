# Disbursement flow: plan (branch `disbursement_flow`)

**Owner:** Engine developer · **Started:** 2026-12-18 · **Status:** DF1 and DF2 approved; DF3 (UI and sign-in) built, awaiting review; DF4 part 1 (golden tests loaded, 11/11 pass) built, awaiting review · **Updated:** 2026-12-22

> Milestones are named **DF1–DF6** so they can't be confused with the decisions D1–D54 in `docs/DECISIONS.md`. Disbursement decisions start at D55.

## Goal

Build the rules engine and the UI for **disbursement review routing**, following the procedure
**DISB-ROUTE-001 v0.1** (`docs/disbursement/DISB-ROUTE-001-procedure-v0.1.md`, written by the Business SME).

1. A **GoRules model** of the procedure's 7-row decision table (first match wins), with the thresholds as named
   parameters. It only ever receives checked inputs: the data check before row 1 is done in Python (item 2, D56).
2. A **decision engine** in Python around it, which checks the request, runs the data check before row 1,
   and returns the route, the reason code, the matched row, a plain-English explanation and the procedure version.
3. A **Decision API** that the UI, the tests and the team's other pieces call.
4. A **UI** that business partners can follow without help. Its centrepiece is a **side-by-side
   comparison, like a git diff**: "this is what the legacy code decided, this is what the rules engine
   decided", with every difference highlighted. Around it: decide a payment, see the rule table, see the
   checks and test results, and navigate the rules and their dependency graph.
5. A **divergence harness** that runs the same inputs through the Legacy engineer's Python code and through the
   model, so the two planted errors show up as differences in that comparison view.

## Agreed on the call (2026-12-18)

- The Engine developer builds the rules engine code for the disbursement workflow **and the UI**.
- The UI's key screen is the legacy vs rules-engine comparison. It has to be easy to see at a glance,
  because the Product lead will show it to business partners who aren't technical.
- The architecture is right, but the **names should change** for the team version (for example "store"
  and "store manager"). See "Naming" below.
- Get the basic flow working on Python first. A master orchestrator that routes questions to
  language-specific agents (COBOL, Java, SQL) is **phase 2**, and it's the hard part.
- **A human stays in the loop** for anything an agent does. Nothing is approved or released by an agent alone.
- Login can be simple for the demo: one sign-in with a long timeout (12 to 24 hours) and a manual refresh.
  SSO, entitlements and agent identity are designed later.
- Position the demo as a **business workflow** benefit, not only a tech project, and show a
  **future-state picture**: where it goes in phases, after the basic flow works.
- The Engine developer to gather notes on how large companies run multi-agent engineering workflows
  (orchestrator, critic, judge, PR handover) and share them in the team chat.

## Roles

People are named by role in this repo, never by name (CLAUDE.md rule 11, D69).

| Role | Owns |
|---|---|
| Product lead | Direction and review |
| Business SME | The procedure, the golden tests, the demo story |
| Extraction engineer | The Rule Card schema, blind extraction, the divergence report, the card-to-GoRules mapping |
| Legacy engineer | The synthetic legacy code, the answer key, the test data, the catalog page |
| Engine developer | The repo, the GoRules model, the Decision API, the UI |

## Sources of truth

| What | Owner | Where | Role |
|---|---|---|---|
| Procedure (the policy) | Business SME | `docs/disbursement/DISB-ROUTE-001-procedure-v0.1.md` (+ `.docx`) | The model follows it. When in doubt, it wins. |
| Golden tests (11) | Business SME | In the procedure document (section "Disbursement routing golden tests", added Dec 21); transcribed to `answer-keys/disbursement-golden.json` (the Business SME's file name and folder; D68) | The referee. All must pass. |
| Our own tests | Engine developer | `decision/golden/boundary_tests.yaml`, marked as ours | Boundaries and edge cases. Never replace the golden tests. |
| Legacy Python | Legacy engineer | **Outside this repo** | Kept out so extraction stays blind. |

The Engine developer has read the procedure, so they must not write the extraction inputs (adapter, vocabulary)
for the Legacy engineer's code; that keeps the blind extraction honest.

## Contract v0 (built in DF1; field names to agree with the Legacy engineer)

**Input** (`POST /api/v1/decisions/disbursement-routing/evaluate`; path to decide at DF2). Every field is required.

| Field | Type | Notes |
|---|---|---|
| `request_id` | string, non-empty | For the audit record. Missing or empty: request error |
| `business_date` | date, `YYYY-MM-DD` | For the audit record; days are counted to this date (A4). Missing, malformed or not a real date: request error |
| `amount` | string: a plain number with at most 2 decimals, e.g. `"50000"`, `"50000.5"`, `"50000.00"`; normalised to 2 places | A string, so money never passes through a float. No exponent, comma, plus sign or spaces; a JSON number is unreadable; a leading minus is read and then fails "more than 0.00" (A5, D58) |
| `payee_type` | `"first_party"` or `"third_party"` | Exact, lowercase. Anything else is HLD-DATA (A5): sorting payees into the two types is the caller's job |
| `payee_age_days` | integer ≥ 0 | 0 = added today or one-time payee |
| `contact_change_on_record` | boolean | `false` means "no contact change on record", so row 5 doesn't apply |
| `days_since_contact_change` | integer ≥ 0, or `null` | The key is always required. A number when `contact_change_on_record` is `true`; `null` when `false` (A2) |
| `account_restricted` | boolean | |
| `exploitation_concern` | boolean | |
| `method` | `"wire"`, `"ach"` or `"check"` | Exact, lowercase. Anything else is HLD-DATA (A5) |
| `same_day_prior_amount_to_payee` | string, same format as `amount`, 0.00 or more (a minus sign is refused, even in `"-0.00"`: A5, D70) | **Required**, for split requests (A3): `"0.00"` means none; leaving it out gives HLD-DATA (the procedure: never guess a missing value) |

- **Unknown fields are a request error, not a decision** (D57): the engine and CLI raise a validation error naming the field (CLI exit code 2; a 422 in the API at DF2). Nothing is routed and there is no HLD-DATA.
- **HLD-DATA is only for a missing or unreadable fact:** every field above except `request_id` and `business_date`. Every problem is reported, not just the first.
- `payee_age_days` and `days_since_contact_change` are JSON integers: not strings, fractions or dates (A4).

**Output:**

| Field | Values |
|---|---|
| `route` | `STRAIGHT_THROUGH`, `CALLBACK`, `SUPERVISOR_APPROVAL`, `HOLD` |
| `reason_code` | `STP`, `CBK-CONTACT`, `CBK-3P-WIRE`, `SUP-LARGE`, `SUP-NEWPAYEE`, `HLD-RESTRICT`, `HLD-EXPLOIT`, `HLD-DATA` |
| `matched_row` | `1`–`7`, or `"data_check"` (the step before row 1) |
| `explanation` | One plain-English sentence built from the matched row by fixed code (no LLM). It names the data check as the step before row 1 |
| `data_problems` | `[{field, problem}]`, one per problem, when the decision is `HOLD` / `HLD-DATA`; otherwise empty |
| `procedure` | `{ "id": "DISB-ROUTE-001", "version": "0.1" }` |
| `model_version` | `mv-` + 12 hex of sha256 over the model's canonical JSON (sorted keys), so re-saving with another key order doesn't change it (D60) |
| `inputs_used` | The inputs (amounts normalised to 2 places), plus `combined_amount`. For HLD-DATA, the values as received, and `combined_amount` is `null` when it couldn't be worked out |

## Assumptions until the Business SME answers

Each assumption is coded in one place, has its own test, and is easy to change: `scripts/disbursement_assumptions.py`
(`python -m scripts.disbursement_assumptions` lists them), with one test each in `tests/test_disbursement_assumptions.py`.
A check there fails if an assumption has no test or if the IDs in this table and the module differ.

| # | Assumption | Open question |
|---|---|---|
| A1 | The data check runs before row 1: any missing or unreadable fact gives `HOLD` / `HLD-DATA`, even on a restricted account | HLD-DATA or HLD-RESTRICT when both apply? |
| A2 | "No contact change" is `contact_change_on_record: false` with `days_since_contact_change: null`. A missing field is `HLD-DATA`; `true` with `null` days, or `false` with a number of days, is `HLD-DATA`. The golden tests carry only `days_since_contact_change`: `null` there is read as no change on record, and `null` in any other input as missing (`HLD-DATA`) (D68, to be confirmed) | How will real data show "none" vs "missing"? In the golden tests, does a `null` `days_since_contact_change` mean no change on record? |
| A3 | Split requests: combined amount = `amount` + `same_day_prior_amount_to_payee` (required; `"0.00"` = none), supplied by the caller. The combined amount is used for every amount threshold; the method is the current request's method. The API keeps no history yet | Caller sends the total, or the API adds up the day's requests? Does a $6k ACH plus a $6k wire to the same third party meet row 6? |
| A4 | Day inputs are whole numbers of calendar days, not dates | Days, or dates we convert? |
| A5 | Unreadable means: an amount that isn't a plain number with at most 2 decimals, has a minus sign, or is ≤ 0 (the prior amount may be 0.00, but not `"-0.00"`: D70); a payee type or method outside the fixed lists; days that are negative or not whole numbers. Engine limits, not policy: at most 15 digits before the point, days at most 9 digits (D58) | Is that the right list? Is an unknown payee type HLD-DATA, or third party as the procedure's wording ("anything else is third party") suggests? |
| A6 | Out-of-scope requests (journals, securities transfers, fee debits) aren't modelled. The request has no scope field; one sent anyway is a request error | Reject them, or route them anyway? |
| A7 | Callback outcomes and overrides are out of scope until DF6. The request has no workflow fields; one sent anyway is a request error | Are they part of the demo? |

## Known limitations

- **The first request of a split pair isn't re-routed.** The procedure routes *all* requests to one payee on one business
  date on their combined amount. The engine keeps no history, so the first request was routed on its own amount before
  the second arrived; only the later request sees the combined amount (D59). To fix with the Business SME's answer on A3.
- **ZEN can't tell "missing" from `null`, and a `null` in a comparison cell fails open** (falls through to row 7). This is
  why the data check runs in Python before the model, and why row 5 states its guard explicitly. Details:
  `docs/disbursement/gorules-findings.md` (D56).

## Lessons from Gilded Rose: what it hid, and how this flow handles it

| # | Blind spot in the Gilded Rose work | Why it stayed hidden | What this flow does | Where |
|---|---|---|---|---|
| 1 | "Matches the code" isn't "correct" | There was no independent policy | The procedure is the policy and the golden tests are the referee. Differences between legacy code and the model are reported as divergences | DF1, DF5 |
| 2 | Testing every combination only works for tiny inputs | 3 inputs, 660 combinations | Tests come from the boundaries of the named thresholds, one case per class, seeded random cases, the golden tests and synthetic data. Reports say what was tested | DF1 |
| 3 | No money | Every value was an integer | Decimal end to end (money as strings in JSON). Exact boundary tests at `.99` and `.00`. Check how the engine handles numbers | DF1 |
| 4 | No missing data | Inputs were always present | A data check before the table gives `HLD-DATA`. "None" and "missing" are kept apart | DF1 |
| 5 | No dates | Days were plain counters | Days are counted to the business date. Days for now (A4), dates later | DF4 |
| 6 | Each decision stood alone | One item at a time | Split requests need the same-day total (A3). That state lives outside the table | DF2 |
| 7 | No reason codes or audit | Outputs were just numbers | Every decision returns its route, reason code, procedure version and inputs, and is appended to an audit log | DF1, DF2 |
| 8 | No people in the loop | No workflow | The route (the decision) is kept separate from the status (what happens next). Failed callback becomes Hold; overrides can only make a route stricter; the supervisor must not be the person who entered the request | DF6 |
| 9 | The model had seen the code | Gilded Rose is famous | Synthetic code (good). Extraction stays blind: the legacy code lives outside this repo, and the Engine developer doesn't write its extraction inputs | process |
| 10 | Card identity and split varied between runs | One big method | For one first-match table: one decision card plus one data-check card, and a fixed card-to-model mapping agreed with the Extraction engineer | DF5 |
| 11 | We wrote our own answer key | Calibration only | The golden tests come from the Business SME. Our tests are separate and marked | DF1, DF4 |
| 12 | No API and no UI | Command line only | Decision API (DF2) and UI (DF3) | DF2, DF3 |
| 13 | Rules were explained, decisions weren't | Cards had statements; runtime didn't | Every decision carries a plain-English explanation of the matched row, built deterministically, no LLM | DF1 |
| 14 | No versions of the policy | One fixed kata | Procedure version and model hash on every decision. A new procedure version means a new model version and a fresh test run | DF1 |

## Milestones (one at a time; stop for review after each)

**DF1: engine and model** (approved 2026-12-18)
- `decision/models/disbursement_routing.jdm.json`: GoRules (ZEN) rule model. A Parameters node with the thresholds as named parameters, then the 7-row table with hit policy `first`. It receives checked inputs only.
- `scripts/decision_engine.py`: the request check (unknown fields are a request error), the data check before row 1 (A1–A5, using `scripts/disbursement_assumptions.py`; in Python only, D56), split-request amount (A3), evaluation through `zen-engine`, explanation, procedure version, model hash. CLI: `python -m scripts.decision_engine --case '{...}'`.
- `tests/reference_routing.py`: a plain-Python version written straight from the procedure, used only as a second opinion. A seeded random test compares it with the GoRules model on thousands of inputs; they must agree every time.
- `decision/golden/boundary_tests.yaml` (ours) and a data-driven test runner that also picks up the golden tests once they exist (skipped until then; since DF4 they are `answer-keys/disbursement-golden.json`, D68).
- Must include: 9,999.99 / 10,000.00; 49,999.99 / 50,000.00; 249,999.99 / 250,000.00; payee age 29 / 30; contact change 15 / 16 / none; $300,000 with a recent contact change goes to row 3; restricted plus exploitation goes to row 1; each missing field gives HLD-DATA; a split pair whose total crosses $50,000.
- Acceptance: `pytest -q` and `ruff check .` pass; the CLI prints route, reason code, row, explanation and version.
- Follow-ups after review (D61): `tests/test_model_mutations.py` (23 mutants built in memory; all caught); the engine refuses to call the model with a `None` (except the A2 null) or a float, and refuses to explain a row with another row's reason code; the fail-open finding is go/no-go item 1 in `gorules-findings.md`.

**DF2: Decision API** (approved 2026-12-20, with the A2 exception in D61 accepted; D65)
- `studio/api/main.py` (FastAPI; router in `studio/api/disbursement.py`). **Decided at DF2:** every path under `/api/v1/`, to match ARCHITECTURE's `/api` prefix (D62).
  - `POST /api/v1/decisions/disbursement-routing/evaluate`: 200 with the decision, including HOLD / HLD-DATA; 422 naming the field for a request error (not routed, not logged).
  - `GET /api/v1/rules`; `GET /api/v1/rules/disbursement-routing`: the data-check step, the 7 rows (each condition as written and in plain English), the parameters, A1–A7, the procedure details and the model version.
  - `POST /api/v1/rules/disbursement-routing/tests`: the boundary tests and the golden tests (when present), each case with expected, actual and pass/fail.
  - `GET /api/v1/comparisons/disbursement-routing`: per case, inputs, legacy output, engine output (live) and differences. The legacy side is `decision/compare/mock_legacy_results.json`, labelled **MOCK** (hand-written for UI development, not the Legacy engineer's code; three cases differ on purpose). DF5 replaces it (D64).
- Listens on 127.0.0.1 only; CORS for `http://localhost:5173` only; no login until DF3 (since DF3: every endpoint except sign-in needs a token, D65).
- Append-only audit log of decisions in `workspace/audit/decisions.jsonl` (`scripts/decision_audit.py`; not `store/`, which only `store_manager` writes). **Decided at DF2: demo-only.** `workspace/` is gitignored and local, so it does **not** meet the procedure's 7-year retention, and it records no releaser yet (DF6). Real retention needs a durable, access-controlled store; to design with the team (D63).
- `docs/disbursement/api-contract-v0.md` (for the Legacy engineer) matches the OpenAPI at `/docs`; a test checks it.
- CLIs behind the endpoints: `scripts/decision_tests.py`, `scripts/decision_compare.py`, `scripts/decision_audit.py`.

**DF3: UI** (built 2026-12-20; awaiting review; D65–D67)
- `studio/web/`, five views:
  - **Compare** (the demo's centrepiece): for each test case or payment, legacy output and rules-engine output side by side, like a git diff, with differences highlighted, plus the reason code and the matched row on the engine side. Until the Legacy engineer's code exists, it reads a clearly labelled **mock** results file; DF5 swaps in the real legacy run.
  - **Decide**: a form for the inputs; the result shows the route, reason code and explanation, and highlights the matched row.
  - **Rule**: the data check (shown as a step before row 1), the decision table, its parameters and the procedure version.
  - **Checks**: golden and boundary tests, pass or fail per case.
  - **Graph**: the rules and how they depend on each other.
- **Decide at DF3:** sign-in with the three existing mock users (`config/users.yaml`), a 24-hour token and a manual refresh button; role-specific screens later.
  **Decided (D65):** `POST /api/v1/auth/login` (JWT, HS256, 24 hours, secret `STUDIO_JWT_SECRET` in `.env`), `GET /api/v1/auth/me`, `POST /api/v1/auth/refresh`; `GET /api/v1/auth/login` lists the users for the sign-in screen. Every other `/api/v1` endpoint needs the token. All roles see all views.
- Built: Compare is the landing page (summary banner with a MOCK badge, a diff-style list with an "Only differences" filter, and a details page per case with the inputs, both answers, the explanation and the decision table with the matched row highlighted); Decide (plain labels and help text from the procedure; request errors next to the field); Rule (data check, the 7 rows exactly as in the procedure (D66), thresholds, A1–A7 with open questions, versions); Checks (run, totals, one line per case, a note that the golden tests haven't arrived); Graph (request → data check → rows 1–7 → four routes; click a step for its condition and reason code).
- Tests: `tests/test_api_auth.py` (sign-in, refresh, every endpoint needs a token, bad and expired tokens, the secret); Playwright end to end in `studio/web/e2e/` (sign-in; Compare shows 3 differences and the filter works; Decide gives SUP-LARGE for the procedure's $300,000 example; Checks shows 72 passed; Rule; Graph), with screenshots in `workspace/screenshots/`.

**DF4: golden tests and the Business SME's answers**
- Load the 11 golden tests; all pass. Update A1–A7 from the Business SME's answers, each with a test.
- Part 1 built (2026-12-22, D68): golden tests loaded, **11/11 pass** with no change to the model, the engine, the assumptions' behaviour or the boundary tests (83/83 in all).
  - Source: the procedure document itself ("Disbursement routing golden tests", added Dec 21; pages 1–3 unchanged, still v0.1 draft). The Markdown copy was regenerated with pandoc; its policy part is byte-identical to the previous copy.
  - `answer-keys/disbursement-golden.json`: the Business SME's file name and folder and seven input names, amounts as 2-decimal strings, `null` for a missing value. `scripts/decision_tests.py` maps each case to the 11-field request (`golden_request`) and runs it through the same runner as the boundary tests, so pytest, the API (`golden_present: true`) and the Checks view show it with no new shapes.
  - The null reading (`null` days = no contact change on record; `null` elsewhere = missing, HLD-DATA) is recorded with A2, to be confirmed.
  - Tests: each golden case runs in pytest; the mapping refuses any value it doesn't recognise; a test checks the JSON against the procedure's Markdown copy cell for cell; a test keeps the file away from the extraction side (CLAUDE.md rule 5, widened in D68).
- Still open: the Business SME's answers to A1–A7 (and the A2 null reading). The `run_golden.py` runner and the Business SME's own JSON haven't been delivered; when they are, compare them with this file before using them.

**DF5: divergence harness and Rule Cards**
- Run the same inputs through the Legacy engineer's Python code (via an adapter written by someone who hasn't read the procedure) and through the model. Report every difference; the two planted errors should appear, and the Compare view switches from the mock file to these real results.
- Rule Card(s) for the model; card-to-GoRules mapping agreed with the Extraction engineer.
- **Decide at DF5:** a second adapter for the Legacy engineer's code, and the CLAUDE.md rule 7 change it needs (rule 7 names only `adapters/gilded_rose.py` today).
- **Decide at DF5:** a separate checkout for extraction, so the extractor (and, in handoff mode, the Claude Code window that answers it) can't see the procedure, the rule model or the golden tests. Blind extraction depends on it.

**DF6: workflow and GoRules verdict**
- Status transitions: callback outcome, raise-only overrides, the supervisor separation rule.
- `docs/disbursement/gorules-findings.md` (running notes started in DF1): go/no-go on GoRules, with measured facts (decimals, trace, editor, speed) and a comparison with Drools/DMN and IBM ODM.

## Naming (proposal, to confirm with the Business SME)

The concepts stay; the names become clearer for a team and business audience. New disbursement code uses
the new names. The existing Fossils extraction pipeline keeps its current names until we decide whether
the team version moves to a new repo.

| Today (Fossils) | Proposed |
|---|---|
| `store/` | **Rules Catalog** (`catalog/`) |
| `store_manager.py` | **Catalog service** (`catalog_service.py`) |
| Evidence gates E1–E7 | **Checks** |
| Rule Card | Rule Card (unchanged) |
| Decision model (GoRules JDM) | **Rule model** |
| Fossils Studio | Fossils Studio (the Product lead's name for it; unchanged unless the Product lead says otherwise) |

## Future phases (for the future-state picture, not built now)

1. **Phase 1 (now):** one rule, one legacy language (Python), end to end: extraction, rule model,
   comparison, UI, a human approving every card.
2. **Phase 2:** a master orchestrator that understands a question or a codebase and hands it to the right
   language agent (COBOL first, then Java and SQL), passing the right context. Human approval on every step.
3. **Phase 3:** keep rules current automatically. A GitHub workflow runs on every pull request, finds the
   business rules the change touches, updates the cards and documentation, and records who changed what
   and when, so engineers don't have to remember. (This is the parked "Loop B", brought back.)
4. **Phase 4:** enterprise scale: system by system rollout, SSO, entitlements and agent identity, an
   infrastructure and sandbox model, and a KPI view for leaders.

## How the Product lead's guidance applies here

- **Explainable first:** every decision says why, in plain English, from the matched row.
- **Layout:** `scripts/` for the engine, `studio/` for API and UI, `docs/` for the plan and decisions. `agents/` and `skills/` unchanged. Loop B stays in `parked/`.
- **Rule engine at the executable stage:** this rule is executable, so it runs in GoRules. Our Rule Card stays the record (DF5).
- **Learn from CodeEffects:** typed inputs and plain-English rendering of rules and decisions.
- **Don't break what exists:** the Fossils extraction pipeline and its prompt version are untouched.

## Open questions

- **Business SME:** A1–A7 above, in particular:
  - an unknown payee type: HLD-DATA (our choice), or third party, as "anything else is third party" suggests?
  - split requests: does a $6k ACH plus a $6k wire to the same third party meet row 6? (DF1 uses the current request's method.) And should the first request of a pair be re-routed when the second arrives?
  - the golden-test format: we propose the format of `decision/golden/boundary_tests.yaml` (a `base` request, then per case: ID, title, inputs, fields removed, expected route, reason code and row, and the HLD-DATA fields);
  - the naming proposal; whether the team version should move to a new repo.
- **Legacy engineer:** agree the contract field names; where the legacy code lives; whether the legacy code will read the same input JSON.
- **Extraction engineer:** which card fields map to which table columns; how they want to receive the model for review.
