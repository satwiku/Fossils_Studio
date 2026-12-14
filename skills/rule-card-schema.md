---
id: skill-rule-card-schema
version: 1.0.0
schema: skills/schemas/rule-card.schema.json
used_by: [agents/extractor-agent.md, scripts/check_evidence.py, scripts/store_manager.py]
---

# Skill: Rule Card schema (v1.0)

A Rule Card is one JSON object describing one business rule. The machine contract is `skills/schemas/rule-card.schema.json`. This page explains each field and who fills it in.

## Who writes what
| Field | Filled by | Notes |
|---|---|---|
| `schema_version` | agent | always `"1.0"` |
| `draft_ref` | agent | `d1`, `d2`, … unique within one file's extraction |
| `id`, `version`, `binding_key`, `history` | store_manager | never written by an agent |
| `status` | agent writes `"draft"`; scripts and SMEs change it later | |
| `name` | agent | business words, ≤ 80 characters, no code names |
| `type` | agent | one of the 7 types; see the decision order in `rule-discovery.md` |
| `statement` | agent | one or two plain-English sentences a business reader understands |
| `inputs`, `outputs` | agent | `name` from the vocabulary, plus `term`, `type` and `unit` |
| `logic` | agent | see `rule-notation.md` |
| `parameters` | agent | business-adjustable values, with where each lives (`path`, `line`) |
| `exceptions` | agent | what the code does today at edges and errors; add an `sme_question` when unsure |
| `depends_on` | agent | `draft_ref`s from this extraction or IDs of frozen (approved) cards |
| `source.path`, `source.symbol`, `source.lines` | agent | copy the symbol name exactly as in the facts file |
| `source.commit`, `source.span_hash`, `source.repo_key`, `source.language` | scripts | |
| `covers_candidates` | agent | the facts candidate IDs this card explains (at least one) |
| `test_vectors[].inputs`, `.purpose` | agent | at least 3; inputs use vocabulary input names only |
| `test_vectors[].observed`, `.notation_result`, `.passed` | scripts | **an agent never writes these** |
| `evidence`, `provenance`, `review` | scripts and SMEs | |
| `notes` | agent or SME | quirks, open questions |

## Status lifecycle (enforced by store_manager)
```
draft ──evidence ok──► in_review ──SME──► approved | approved_with_edits | rejected
  └──evidence fails twice──► evidence_failed
approved | approved_with_edits ──SME edits, evidence passes again──► approved_with_edits (version bump)
approved ──new version──► superseded        approved ──no longer in code──► retired
rejected ──next run redrafts it──► in_review | evidence_failed (same id, new version)
```
`draft` is the status you write. It is never stored: when your card is saved, the scripts set `in_review` or `evidence_failed` straight away.

## IDs, versions and matching across runs
- `id` = `<REPO_KEY>-R<NNN>`, assigned by store_manager when a draft is first saved, never reused.
- `binding_key` = `<path>::<symbol>::<first 12 hex of span_hash>::<coverage hash>`, where the coverage hash comes from the line offsets of the card's `covers_candidates` inside `source.lines`. Two rules over the same lines that explain different candidates get different keys. A new draft with the same binding key as an existing card **reuses that card's ID**, so the same rule keeps its ID from run to run, as long as it keeps the same `source.lines` and `covers_candidates`.
- `version`: drafts `0.<run number>.0`. First approval → `1.0.0`. Approval with edits to statement or terms → minor bump. Any change to `logic`, `inputs` or `outputs` → major bump.

## Golden examples (from other domains; copy the shape, not the content)
- `skills/examples/example-calculation.json`: an approved calculation with system fields filled in.
- `skills/examples/example-decision.json`: a draft decision with a parameter and a business override, exactly as an agent should write it.
- `skills/examples/example-invariant.json`: a draft invariant (a control gate written as "always true afterwards").
