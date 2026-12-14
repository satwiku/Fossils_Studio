---
id: build-orchestrator
role: Describes Loop A for people. It is executed by scripts/build_run.py, which is deterministic Python, not an LLM.
implemented_by: ../scripts/build_run.py
uses:
  - ../scripts/snapshot_repo.py
  - ../scripts/extract_code_facts.py
  - ../agents/extractor-agent.md
  - ../scripts/check_evidence.py
  - ../scripts/store_manager.py
  - ../scripts/evaluate_run.py
---

# Build orchestrator (Loop A)

Why Python and not an agent: choosing files, ordering, retrying and counting are rules, not judgment. Keeping them in code makes two runs on the same commit behave the same, which is what lets us measure stability.

## One run, step by step
1. **Start.** `store_manager.start_run(repo_key, batch)` creates `store/runs/<KEY>/<run_id>/run.json` with status `running`.
2. **Snapshot.** Make sure `workspace/snapshots/<KEY>/<commit>/` exists and its file hashes match the manifest. If they don't, stop with an error.
3. **Facts.** Run `extract_code_facts.py` on each file in the batch, in sorted path order. Save to `runs/<run_id>/facts/<path>.json`.
4. **Prepare feedback.** From the Store: the frozen (approved) cards and the open feedback (rejected cards and `missed_rule` flags) for each file.
5. **Extract.** For each file, in sorted order: build the agent input (numbered source, facts, vocabulary, frozen, feedback), call the extractor agent through `llm_client`, and save the raw response to `runs/<run_id>/extraction/<path>.attempt<N>.json` and the call log to `runs/<run_id>/llm/`.
6. **Fill system fields.** Add `source.commit`, `source.repo_key`, `source.language` and `source.span_hash`, and set `schema_version`.
7. **Evidence.** Run `check_evidence.py` on every draft. If any card fails, send that file's failures back to the agent **once** (step 5 with the error payload), then check again.
8. **Save.** `store_manager.save_drafts(...)` resolves `draft_ref`s to IDs (reusing IDs by `binding_key`), sets status `in_review` (passed) or `evidence_failed`, writes the dispositions, and makes one git commit that also includes that file's run artifacts (facts, extraction, LLM logs, evidence).
9. **Coverage.** Every candidate must have exactly one disposition. If not, the run is marked `incomplete` and the missing IDs are listed.
10. **Regenerate.** `store_manager.regenerate(repo_key)` rebuilds `rules.md`, `coverage.md`, `graph.json` and the search index.
11. **Metrics.** `evaluate_run.py` writes `metrics.json`. Precision and recall are included only if an answer key exists, and the key is never shown to any agent.
12. **Finish.** `run.json` status becomes `completed`, `completed_with_failures` or `failed`, with timings, token counts and counts per stage.
