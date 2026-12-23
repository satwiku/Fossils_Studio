# Legacy context layer (design proposal)

**Status: design only. Nothing here is wired into the pipeline.** The current Rule Card schema (v1.0)
and gates are unchanged. These files came out of a team review on Dec 14, 2026, which pointed out that
v1.0 captures one rule's logic and proof but not legacy-system context: how files, programs, copybooks,
datasets and jobs connect.

**Schema ownership:** in the team plan, the Extraction engineer owns the Rule Card schema (v0), and that v0 is canonical
for the team demo. This folder is input to it, not a competing schema.

## Files

| File | What it is |
|---|---|
| `graph.example.json` | Example system graph for a synthetic payment-routing program (COBOL, JCL, copybooks, one Java method) |
| `card.example.json` | Example Rule Card that points into the graph |
| `check_graph_refs.py` | Prototype of the proposed graph-reference gate |

Run the checker from the repo root:

```
python docs/design/legacy-context/check_graph_refs.py \
  docs/design/legacy-context/graph.example.json docs/design/legacy-context/card.example.json
```

Expected output: no errors, no orphan nodes, 14 edges, 1 unresolved (on purpose).

## Two layers

1. **System graph, one per repo and commit.** Built by parsers, not by the LLM. Nodes are things
   (jobs, job steps, programs, file handles, copybooks, fields, datasets, Java methods and fields).
   Edges are connections (`contains`, `runs`, `declares`, `assigned_to` via a job step's DD name,
   `record_layout`, `includes`, `defines`, `calls`, `reads`), each citing the line where it happens.
2. **Rule Cards point into the graph.** A card stores node references only. Call paths, entry points
   and datasets are derived from the graph at query time, so they can't go stale, and a rule can have
   many call paths and run in both batch and online.

## Rules

- Every node a card cites must exist in the graph (the proposed gate).
- Every source keeps `path`, `lines`, `commit` and `span_hash`, so a card can detect that its code changed.
  The graph records its `commit`, and the card's `graph_commit` must match it.
- Every edge has `resolved: true/false`. An unresolved edge gives a `reason`, and resolved edges may say
  `resolved_by` (`parser`, `jcl`, `runtime_trace`, `sme`). Reports show the unresolved count next to
  coverage, so the graph never looks more complete than it is.
- Evidence level is one fixed list: `executed` (the real program ran), `harnessed` (the decision logic ran
  with its I/O stubbed out), `cited` (not run; grounded in exact lines and SME review).
- Governance facts (owner, policy reference, risk, policy alignment) go in `assertions`, each with
  `asserted_by` (`parser`, `llm`, `sme`, `policy_doc`, `tests`) and its evidence. An LLM assertion is an
  unverified claim. "Diverges from the procedure" should be backed by tests: golden tests that fail on the
  code and pass on the procedure model.
- No `implemented_in` link between COBOL and Java versions until behaviour agrees on one shared input set,
  run through two adapters.

## Known limits

Static parsing can't resolve everything in COBOL: calls through a variable, CICS LINK/XCTL with a variable
program name, COPY REPLACING, REDEFINES, and file handles that only the JCL maps to real datasets. Those
become unresolved edges with a reason, resolved later by JCL parsing, runtime traces or an SME.

Owner, policy reference, risk and alignment can't come from code. They need a person, a policy document or
tests.

## What adopting this would change

This is not a small change. `source` becoming `sources` touches the card schema, gates E1 and E2, the
binding key and identity matching (D48), and every stored card, which needs a migration from v1.0.
What stays is the approach: parse, extract, check against evidence, store, review.

## Suggested order, smallest slice first

1. Multiple sources, each keeping `commit` and `span_hash`, plus a v1.0 migration.
2. The graph-reference gate.
3. The fixed list of evidence levels.
4. Static calls and the JCL-to-dataset mapping, with `resolved` on every edge and the unresolved count reported.
5. `asserted_by` on governance fields.
6. Policy and governance last.
