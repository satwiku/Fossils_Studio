# Disbursement routing API: contract v0

**Status:** v0, built in milestone DF2 (2026-12-18); sign-in added in DF3 (2026-12-20); golden tests loaded in DF4 (2026-12-22). Synthetic data only. Procedure: DISB-ROUTE-001 v0.1 (draft, by the Business SME).
**Matches:** the OpenAPI that the running API serves at `/docs` (JSON at `/openapi.json`). A test (`tests/test_api_disbursement.py`) fails if the endpoints, the request and decision fields, or the enums below differ from it.

## Running it

```
python -m studio.api.main                       # or: uvicorn studio.api.main:app --host 127.0.0.1 --port 8000
open http://127.0.0.1:8000/docs                 # interactive OpenAPI
```

- Base URL: `http://127.0.0.1:8000`. Every path is under `/api/v1/`.
- **The API listens on 127.0.0.1 only.** CORS allows `http://localhost:5173` (the UI dev server) and no other origin.
- **Sign in first.** Every `/api/v1/` endpoint except sign-in needs `Authorization: Bearer <access_token>`, from `POST /api/v1/auth/login` (see "Sign-in" below). Without a valid token the answer is **401**. The token lasts 24 hours; `POST /api/v1/auth/refresh` gives a fresh one. `/docs` and `/openapi.json` are public, and `/docs` has an Authorize button.
- The API needs `STUDIO_JWT_SECRET` in `.env` (at least 32 characters; see `.env.example`). Without it, sign-in and every protected endpoint answer **503**, saying so.
- JSON in, JSON out (`Content-Type: application/json`).

## Conventions

- **Money is a string**, so it never passes through a float: `"50000"`, `"50000.5"` and `"50000.00"` are all fine and are read as 50,000.00. At most 2 decimals; no exponent (`"5e4"`), comma, plus sign or spaces. A JSON number (`50000`) is not accepted as money.
- **Days are JSON integers** (`12`), not strings, fractions or dates.
- **Every request field is required.** "No contact change on record" is `contact_change_on_record: false` with `days_since_contact_change: null`. The key itself must still be present.
- **Two kinds of "bad input", on purpose:**

| What's wrong | Result | Logged |
|---|---|---|
| A procedure fact (anything except `request_id` and `business_date`) is missing or unreadable | **200**, a normal decision: `route: HOLD`, `reason_code: HLD-DATA`, `matched_row: "data_check"`, and every problem in `data_problems`. The procedure says: never guess a missing value. | yes |
| The request breaks the contract: an unknown field, a missing or bad `request_id` / `business_date`, a body that isn't a JSON object, or invalid JSON | **422**, naming each field. Not routed. | no |

## Endpoints

### `POST /api/v1/decisions/disbursement-routing/evaluate`

Routes one request: the data check first, then the 7-row table (first match wins). Each decision is appended to the audit log (`workspace/audit/decisions.jsonl`; demo only, see below).

- **200**: a decision (see "Decision fields"). This includes HOLD / HLD-DATA.
- **422**: a request error (see "Request errors").
- **401**: not signed in, or the session has ended (true of every endpoint below except sign-in).

Request:

```json
{
  "request_id": "SYN-0001",
  "business_date": "2026-12-18",
  "amount": "4800.00",
  "same_day_prior_amount_to_payee": "0.00",
  "payee_type": "first_party",
  "payee_age_days": 400,
  "contact_change_on_record": false,
  "days_since_contact_change": null,
  "account_restricted": false,
  "exploitation_concern": false,
  "method": "ach"
}
```

Response, 200:

```json
{
  "route": "STRAIGHT_THROUGH",
  "reason_code": "STP",
  "matched_row": 7,
  "explanation": "The data check before row 1 passed and none of rows 1 to 6 applies, so row 7 sets the route: Straight through (STP).",
  "data_problems": [],
  "procedure": {"id": "DISB-ROUTE-001", "version": "0.1"},
  "model_version": "mv-35d3ccb04b71",
  "inputs_used": {
    "request_id": "SYN-0001", "business_date": "2026-12-18", "amount": "4800.00",
    "same_day_prior_amount_to_payee": "0.00", "payee_type": "first_party", "payee_age_days": 400,
    "contact_change_on_record": false, "days_since_contact_change": null, "account_restricted": false,
    "exploitation_concern": false, "method": "ach", "combined_amount": "4800.00"
  }
}
```

The same request with `"amount": "50,000.00"` and no `method` gives a 200 HLD-DATA decision:

```json
{
  "route": "HOLD",
  "reason_code": "HLD-DATA",
  "matched_row": "data_check",
  "explanation": "The data check before row 1 failed (amount '50,000.00' is not a plain number with at most 2 decimals (no exponent, comma, plus sign or spaces); method missing), so the route is Hold (HLD-DATA) and no row was checked.",
  "data_problems": [
    {"field": "amount", "problem": "'50,000.00' is not a plain number with at most 2 decimals (no exponent, comma, plus sign or spaces)"},
    {"field": "method", "problem": "missing"}
  ],
  "procedure": {"id": "DISB-ROUTE-001", "version": "0.1"},
  "model_version": "mv-35d3ccb04b71",
  "inputs_used": {"amount": "50,000.00", "combined_amount": null, "…": "the other fields as received"}
}
```

### `GET /api/v1/rules`

The rules the API serves: today, one.

```json
[{"id": "disbursement-routing", "name": "Disbursement review routing",
  "procedure": {"id": "DISB-ROUTE-001", "version": "0.1"}, "model_version": "mv-35d3ccb04b71",
  "rows": 7, "href": "/api/v1/rules/disbursement-routing"}]
```

### `GET /api/v1/rules/disbursement-routing`

Everything the Rule view needs, read from the GoRules model itself:

| Field | Content |
|---|---|
| `procedure` | ID, version, title, status, date, author, business owner, source document, `synthetic: true` |
| `model_version`, `model_file`, `hit_policy` | `mv-…`, `decision/models/disbursement_routing.jdm.json`, `first` |
| `steps` | The data check: the step before row 1. Its outcome (HOLD / HLD-DATA) and, per field, what it requires and which assumptions apply |
| `columns` | The table's columns: `id`, `field`, `label` |
| `rows` | The 7 rows in order: `row`, `conditions` (each with the cell as written and in plain English), `when` (all conditions in one sentence), `route`, `route_label`, `reason_code`, `description` |
| `parameters` | The named thresholds: `name`, `value` (a string), `unit` (`USD` or `days`), `display`, `used_in_rows` |
| `assumptions` | A1–A7: `id`, `statement`, `open_question`, `where` (the code that carries it) |
| `procedure_table` | The routing table **exactly as written in the procedure** (`source`, `columns`, `rows` of cells; `""` is a blank cell), read from its Markdown copy, for display. A test checks each row's route and reason code against the model's |

One row, as served:

```json
{"row": 4, "route": "SUPERVISOR_APPROVAL", "route_label": "Supervisor approval", "reason_code": "SUP-NEWPAYEE",
 "description": "New third-party payee: Supervisor approval",
 "when": "Amount, combined (USD): $50,000.00 or more and Payee type: Third party and Payee age (days): under 30 days",
 "conditions": [
   {"field": "combined_amount", "label": "Amount, combined (USD)", "cell": ">= params.new_payee_amount", "text": "Amount, combined (USD): $50,000.00 or more"},
   {"field": "payee_type", "label": "Payee type", "cell": "\"third_party\"", "text": "Payee type: Third party"},
   {"field": "payee_age_days", "label": "Payee age (days)", "cell": "< params.new_payee_age_days", "text": "Payee age (days): under 30 days"}]}
```

### `POST /api/v1/rules/disbursement-routing/tests`

Runs our boundary tests (`decision/golden/boundary_tests.yaml`, 72 cases) and the Business SME's golden tests (`answer-keys/disbursement-golden.json`, 11 cases `GT-01` to `GT-11`, from the procedure document; D68). The golden suite has `golden: true` and its `source` names the procedure section; each golden case's `inputs` is the 11-field request built from the seven golden inputs (request ID = test ID, `business_date` 2026-12-21, `same_day_prior_amount_to_payee` "0.00"). If the golden file were missing, its suite would have `present: false` and `golden_present` would be `false`. Returns a `summary` (`total`, `passed`, `failed`, `golden_present`), the procedure, the model version, and per suite each case with its `inputs`, `expected`, `actual`, `passed` and the engine's `explanation`. Test runs are not decisions and are not logged.

```json
{"summary": {"total": 72, "passed": 72, "failed": 0, "golden_present": false}, "…": "…"}
```

### `GET /api/v1/comparisons/disbursement-routing`

Legacy versus rules engine, case by case: `inputs`, `legacy` (`route`, `reason_code`), `engine` (`route`, `reason_code`, `matched_row`, `explanation`, computed live), `differences` (one entry per field that differs) and `match`.

**Until DF5 the legacy side is MOCK** (`mock: true`; the `label` says so): `decision/compare/mock_legacy_results.json`, hand-written by the Fossils team for UI development. It is **not** output of the legacy code, and three of its ten cases differ from the engine on purpose. DF5 replaces it with the real legacy run.

```json
{"id": "C-03", "legacy": {"route": "STRAIGHT_THROUGH", "reason_code": "STP"},
 "engine": {"route": "SUPERVISOR_APPROVAL", "reason_code": "SUP-NEWPAYEE", "matched_row": 4, "explanation": "…"},
 "differences": [{"field": "route", "legacy": "STRAIGHT_THROUGH", "engine": "SUPERVISOR_APPROVAL"},
                 {"field": "reason_code", "legacy": "STP", "engine": "SUP-NEWPAYEE"}],
 "match": false}
```

### Sign-in

Mock users from `config/users.yaml`, no passwords (demo only; SSO, entitlements and agent identity come later). The token is a JWT signed with HMAC-SHA256 (`alg: HS256`); any other algorithm is refused. Its user's name and role are always read from `config/users.yaml`, never trusted from the token. All roles can call every endpoint for now. A 401 has the body `{"detail": "<what to do, in plain words>"}` and the header `WWW-Authenticate: Bearer`.

### `GET /api/v1/auth/login`

Who can sign in. **Public** (the sign-in screen needs it before there is a token). Body: `{"users": [{"username": "runner1", "display": "Riya (Runner)", "role": "runner", "role_label": "Runner"}, …]}`.

### `POST /api/v1/auth/login`

Body `{"username": "runner1"}` (no other field). **Public.**

- **200**: `{"access_token": "<JWT>", "token_type": "bearer", "expires_at": "2026-12-21T10:00:00Z", "user": {"username", "display", "role", "role_label"}}`. `expires_at` is 24 hours after sign-in, in UTC.
- **401**: unknown user. **422**: no `username`, or another field. **503**: `STUDIO_JWT_SECRET` not set.

### `GET /api/v1/auth/me`

The signed-in user and when the session ends: `{"user": {…}, "expires_at": "…"}`. **401** without a valid token.

### `POST /api/v1/auth/refresh`

A fresh 24-hour token for the same user, in the same shape as the sign-in answer. It needs a token that hasn't expired yet; after 24 hours the user signs in again. **401** without a valid token.

## Request fields

| Field | Type | Notes |
|---|---|---|
| `request_id` | string, non-empty | For the audit record. Missing or empty: 422 |
| `business_date` | string, `YYYY-MM-DD` | Days are counted to this date. Missing, malformed or not a real date: 422 |
| `amount` | string, money | More than 0.00. Otherwise HLD-DATA |
| `same_day_prior_amount_to_payee` | string, money | Earlier requests to the same payee on the same business date; 0.00 or more; `"0.00"` = none. The amount thresholds use `amount` + this (split requests); the method is this request's |
| `payee_type` | `"first_party"` or `"third_party"` | Exactly. Anything else: HLD-DATA |
| `payee_age_days` | integer ≥ 0 | Days since the payee was added; 0 = added today or a one-time payee |
| `contact_change_on_record` | boolean | `false` = no contact change on record |
| `days_since_contact_change` | integer ≥ 0, or `null` | A number when `contact_change_on_record` is `true`; `null` when it is `false`. The key is required |
| `account_restricted` | boolean | A legal hold, deceased flag or freeze |
| `exploitation_concern` | boolean | Staff have recorded a concern of financial exploitation |
| `method` | `"wire"`, `"ach"` or `"check"` | Exactly. Anything else: HLD-DATA |

## Decision fields

| Field | Values |
|---|---|
| `route` | `STRAIGHT_THROUGH`, `CALLBACK`, `SUPERVISOR_APPROVAL`, `HOLD` |
| `reason_code` | `STP`, `CBK-CONTACT`, `CBK-3P-WIRE`, `SUP-LARGE`, `SUP-NEWPAYEE`, `HLD-RESTRICT`, `HLD-EXPLOIT`, `HLD-DATA` |
| `matched_row` | `1`–`7`, or `"data_check"` (the step before row 1) |
| `explanation` | One plain-English sentence, built by fixed code from the matched row (no AI) |
| `data_problems` | `[{field, problem}]`; empty unless the reason code is `HLD-DATA` |
| `procedure` | `{"id": "DISB-ROUTE-001", "version": "0.1"}` |
| `model_version` | `mv-` + 12 hex characters: a hash of the rule model's content. It changes when the model changes |
| `inputs_used` | The inputs as used (amounts written with 2 decimals) plus `combined_amount`. For HLD-DATA: the values as received, and `combined_amount` is `null` when it couldn't be worked out |

## Request errors

A 422 body has the same shape as FastAPI's own validation errors, one item per problem:

```json
{"detail": [
  {"loc": ["body", "disbursement_type"], "msg": "unknown field (not in the request contract)", "type": "unknown_field"},
  {"loc": ["body", "business_date"], "msg": "required, a date as YYYY-MM-DD", "type": "invalid_request_field"}
]}
```

| `type` | When |
|---|---|
| `unknown_field` | A field that isn't in the contract (for example a scope field like `disbursement_type`, or a workflow field like `callback_outcome`) |
| `invalid_request_field` | `request_id` or `business_date` missing or malformed |
| `not_an_object` | The body is JSON but not an object |
| `json_invalid` | The body isn't valid JSON, or holds a number that can't be recorded as JSON: `NaN`, `Infinity`, a number too large to read (such as `1e999`), a whole number over 4300 digits, or text with a lone surrogate such as `\ud800`; or arrays and objects nested more than 64 levels deep, counting the request object (D70) |

## Not in v0

- **No real login or roles:** mock users and one 24-hour token (DF3). SSO, entitlements and role-specific access come later.
- **The audit log is demo-only.** It is written to `workspace/audit/decisions.jsonl` on the machine running the API: append-only, one line per decision (timestamp, request ID, inputs used, outputs, procedure and model version). It does **not** meet the procedure's 7-year record-keeping, and it records no releaser yet (release is DF6).
- **No history.** The API doesn't add up a payee's requests for the day; the caller sends `same_day_prior_amount_to_payee`.
- **Callback outcomes and overrides** are DF6.

## Questions for the Legacy engineer

1. Are these field names and values workable for the legacy code? Can it read this request JSON as it is?
2. For DF5: can the legacy run give back `route` and `reason_code` per case (in these values), so it can replace the mock file one for one?
3. Where will the legacy code live, so that extraction stays blind to this procedure and to the rule model?
