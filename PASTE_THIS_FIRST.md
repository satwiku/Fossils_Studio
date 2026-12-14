# Paste this into Claude Code (first message)

Copy everything inside the box into the Claude Code panel in VS Code, with your Fossils Studio repo open as the workspace folder.

```
You are building "Rules Hub" iteration 1 inside this repository (Fossils Studio).

Read these files completely before doing anything:
- CLAUDE.md
- docs/CONTEXT.md
- docs/ARCHITECTURE.md
- docs/BUILD_PLAN.md
- docs/LOCAL_SETUP.md (we work locally first: LLM_PROVIDER=handoff, no API key)
Then read every file in agents/, skills/ (including skills/schemas/ and skills/examples/),
adapters/, config/, and scripts/notation.py.

Rules for this whole project:
- Follow CLAUDE.md. Where documents disagree, CLAUDE.md wins.
- Work one milestone at a time, in the order in docs/BUILD_PLAN.md. After each milestone run its
  acceptance commands, show me the output, and stop for my review.
- The files marked PARKED are Loop B. Leave them as they are.
- Never put anything from answer-keys/ into a prompt, skill, agent file or LLM fixture.

In this first reply, don't write code. Reply with:
1. A 10-line summary of the architecture in your own words.
2. The non-negotiable rules from CLAUDE.md as a checklist you will follow.
3. Any contradictions or gaps you found between the documents.
4. Your plan for milestone M0 only.
```

After that, for each milestone, paste the short prompt under that milestone's heading in `docs/BUILD_PLAN.md` (M0, then M1, …).
