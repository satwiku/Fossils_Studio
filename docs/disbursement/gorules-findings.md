# GoRules (ZEN) findings: running notes

**Status:** notes collected during DF1. The go/no-go verdict, with the comparison against Drools/DMN and IBM ODM, is written at DF6.
**Engine:** `zen-engine==2.1.8` (Python bindings to the Rust core, MIT licence), macOS arm64, Python 3.12. Measured on 2026-12-18.

Each finding below is also a test in `tests/test_decision_engine.py` (the `test_zen_finding_*` tests and `test_row_5_states_its_guard`), so a new engine version that behaves differently fails the build.

## Go/no-go item 1: a null makes the table fail open

**What happens.** In a ZEN decision table, a comparison cell such as `>= params.large_amount` whose input is `null` (or missing, which ZEN treats the same) does **not** raise an error. The cell just doesn't match, so the row doesn't match. In our table every row above row 7 needs at least one such cell to match, so **a request whose amount is null skips rows 3, 4 and 6 and lands on row 7: straight through, released with no review.** The same comparison in ZEN's expression API raises `Unsupported type`, so the behaviour isn't even consistent within the engine.

**Why it matters.** For a control like this one, failing open is the worst way to fail: a data error turns into a release with no review instead of a Hold. Nothing in the model, the editor or the trace marks it as unusual. The trace shows an ordinary row 7 match. Measured: `test_zen_finding_null_in_a_comparison_cell_fails_open` (a 300,000.00 request gives SUP-LARGE; the same request with a null amount gives STP).

**Mitigations in place (all four are needed; each is tested):**

| # | Mitigation | Where | Test |
|---|---|---|---|
| 1 | **Input validation before the model.** The data check gives HOLD / HLD-DATA for any missing or unreadable fact, and the table is never consulted (A1, D56). | `scripts/decision_engine.py` `data_check` | the HLD-DATA boundary cases, `test_A1_*`, `test_A5_*` |
| 2 | **Explicit guards in rows.** A row whose condition depends on something being present says so in its own cells. Row 5 checks `contact_change_on_record` is `true` instead of relying on a null days value to fail. | the JDM, row 5 | `test_row_5_states_its_guard` |
| 3 | **A structural test,** because behaviour tests can't see a missing guard: without it the model routes every input the same way. The mutation suite proves it: of the 21 mutants the shape check doesn't reject, "row 5 guard removed" is the only one that behaviour tests miss. | `tests/model_checks.py` `structure_problems` | `test_behaviour_alone_catches_all_but_the_missing_guard` |
| 4 | **An engine invariant.** The engine refuses (`EngineInvariantError`) to call the model with a `None` value, or a float. The only exception is `days_since_contact_change` when `contact_change_on_record` is `false`: that `null` is the procedure's "no contact change on record" (A2), and row 5 guards it (mitigation 2). Even if the data check were bypassed, the table would not get the chance to fail open (D61). | `scripts/decision_engine.py` `check_model_inputs` | `test_engine_invariant_*` |

**For the verdict:** this is a point against using ZEN tables for controls *on their own*. It is manageable when validation, guards, a structural test and an invariant surround the model, as here, but every new rule model needs the same four. At DF6, measure how Drools/DMN and IBM ODM handle the same case. Not yet checked: in DMN's FEEL a comparison with `null` gives `null`, which we expect also fails to match, so the same question may apply there.

## Engine limits (not policy)

These limits come from the engine, not from the procedure. They are part of A5's "unreadable" list only because ZEN can't evaluate larger values exactly. The Business SME does not need to approve them as policy (owner, DF1 review):

- **Amounts:** at most 15 digits before the decimal point (up to 999,999,999,999,999.99). ZEN numbers hold about 28 significant digits; larger ones fail the whole evaluation with "number out of range" (finding 6 below). 15 digits leaves room for the combined amount of a split pair.
- **Day counts:** at most 9 digits (999,999,999).
- A value over a limit gives HOLD / HLD-DATA with a message naming the limit, never a crash and never a route.

## What works

| Topic | Finding |
|---|---|
| Python API | `ZenEngine().create_decision(json_text)` → `.validate()` and `.evaluate(context, {"trace": True})`, synchronous. Returns `result`, `performance` and a per-node `trace`. For a decision table, the trace gives the matched rule's index and `_id`. |
| Hit policy | `first` works as the procedure needs: rows are checked top to bottom, and the first match wins. |
| Named parameters | An expression node (`params.large_amount = 250000.00`, `passThrough: true`) before the table, with cells such as `>= params.large_amount`, works. No threshold is typed into a cell. |
| Decimal arithmetic | Exact inside the engine: `0.1 + 0.2 == 0.3`, and `49999.99 >= 50000` is false. |
| Row notes | Rules can carry `_description`; the engine ignores it. |
| Speed | About 0.13 ms per evaluation (5,000 evaluations in 0.65 s on a laptop), including the trace. |

## What to watch

| # | Finding | Consequence for us |
|---|---|---|
| 1 | **A missing field and a `null` field are the same value** in expressions and table cells (`x == null` is true for both). Only `keys($root)` tells them apart. | ZEN can't carry the procedure's "none versus missing" distinction (A2) by itself. The data check runs in Python before the model (D56). |
| 2 | **A `null` in a table comparison cell fails silently**, and the table fails open. See go/no-go item 1 above. | Four mitigations, all tested (item 1). |
| 3 | Because of 2, a guard like "no contact change on record means row 5 does not apply" can be left out of row 5 and the model still behaves the same. No behaviour test can notice it missing. | Row 5 states its guard explicitly, and a structural test checks it. |
| 4 | **Numbers come back to Python as floats** (`number('50000.10')` → `50000.1`, and large values lose digits). | We pass amounts in as JSON decimal literals and read only the row number, route and reason code back. No money is read from ZEN. |
| 5 | **`number()` accepts exponents** (`"1e6"`). It throws on `"1,000"` and `"abc"`, with an error that names the node but not the field. | The amount format check (A5) can't live in ZEN. |
| 6 | **About 28 significant digits.** Larger numbers in the context fail the whole evaluation with "Invalid JSON … number out of range". | Engine limits in the data check (see "Engine limits" above; D58). |
| 7 | Passing a Python `float` in the context also gave `0.1 + 0.2 == 0.3`, so conversion seems to use the shortest decimal form. We don't rely on it. | Amounts never go in as floats (D58). |

## Mutation testing (DF1 follow-up)

`tests/test_model_mutations.py` breaks copies of the model in memory (23 mutants: each threshold moved by its smallest step, every comparison operator swapped, each pair of neighbouring rows swapped, row 5's guard removed, row 7 given a condition) and checks that the shape check, the structural test, the boundary cases or the reference grid catches each one. All 23 are caught. Day thresholds move by ±1, not ±0.01: day counts are whole numbers, so `< 29.99` routes every input exactly like `< 30`, and no test could tell them apart.

While writing it, a row swap made the engine crash with a `TypeError` while building the explanation (the row-5 sentence got a null day count). The engine now checks that the reason code the model returns for a row is the one that row's explanation is written for, and raises a clear `ModelError` otherwise (D61).

## Still to measure (DF6)

- The GoRules editor: does it open and re-save our JDM unchanged (apart from key order, which `model_version` ignores)? How does a business reader see the parameters node?
- How the trace reads for a business audit, and whether it is enough on its own.
- Versioning and deployment of models (`loader` options: filesystem, zip, callback).
- The same procedure in Drools/DMN and IBM ODM, on the same 72 boundary cases and the 11 golden tests.
