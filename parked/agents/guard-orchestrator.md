---
id: guard-orchestrator
status: PARKED (Loop B, not in iteration 1; do not implement)
---

# Guard orchestrator (Loop B: PR alignment pipeline)

Future role: on every pull request, find the Rule Cards bound to the changed code, run the deterministic checks, ask the alignment agent only when those can't decide, and post a templated report. Outcomes: Pass, Unsure, Code violation, Intended rule change (owner sign-off → new card version), Rule gap.

Kept in the layout so the structure matches the agreed design. It will reuse what iteration 1 builds: code facts, span hashes, Rule Cards, test vectors and the evidence gates.
