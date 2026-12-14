---
id: skill-sme-feedback-loop
version: 1.0.0
used_by: [agents/extractor-agent.md, studio (SME Reviewer screens), scripts/build_run.py]
---

# Skill: SME feedback loop

## SME actions (Fossils Studio, SME Reviewer login)
| Action | Result in the Store |
|---|---|
| Approve | status `approved`; version `1.0.0` (or a bump); frozen for later runs |
| Approve with edits | the SME's edited card must pass the evidence check again first; status `approved_with_edits`; frozen |
| Reject | status `rejected`, at least one tag required, notes recommended; goes into the next run's input |
| Flag a missed rule (on the "not a rule" list) | a review event tagged `missed_rule` on that candidate; goes into the next run's input |

## Tags (fixed list; no free-form tags)
| Tag | Meaning | What the agent must do on the next run |
|---|---|---|
| `wrong_logic` | the notation doesn't match what the code does | re-read the code; rebuild `logic` and vectors |
| `wrong_type` | wrong rule type | re-pick the type with the decision order |
| `missing_exception` | an edge case or error path isn't recorded | add it to `exceptions` |
| `wrong_inputs_outputs` | missing or wrong inputs or outputs | fix them, using vocabulary names |
| `wrong_lines` | the source lines are wrong or too wide | narrow the lines and fix `covers_candidates` |
| `unclear_statement` | the statement is hard for a business reader | rewrite it in plain words |
| `not_a_rule` | this isn't a business rule | don't redraft it; dispose of its candidates as `not_a_rule` with the SME's reason |
| `split` | this card holds more than one rule | split it along the SME's notes |
| `merge` | this card should be merged with another | merge into the card named in the notes |
| `missed_rule` | a candidate dismissed as "not a rule" is a rule | draft a card for it |
| `other` | anything else | follow the notes |

## What the next run receives (built by `build_run.py` from the Store, never from the answer key)
```json
{"frozen": [{"id": "ABC-R003", "name": "...", "source": {...}, "outputs": [...]}],
 "feedback": [{"id": "ABC-R005", "card": {...rejected card...}, "tags": ["wrong_logic"], "notes": "..."},
              {"candidate_id": "path:symbol:22", "tags": ["missed_rule"], "notes": "..."}]}
```
- Frozen cards are never redrafted. Their candidates are disposed of as `covered_by_frozen`.
- A redrafted card keeps its `id` (store_manager matches it by `binding_key`, or by the `id` given in feedback).
