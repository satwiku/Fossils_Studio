# Context: why we're building this, and what has been agreed

## The problem
Large, long-lived applications (20+ years, several stacks) hold business rules inside the code. Few people know what the rules are or how they're applied:
- Developers and business analysts are afraid to change the code because they don't know what will break.
- Every change becomes a new conversation with whoever has been around longest.
- Documentation goes stale because nothing ties it to the code.

## The direction: a maturity ladder, one rule at a time
1. **Explainable** (this work): pull the rules out of the code, document them in a standard format, classify them, link them to source code and to each other, and make them searchable and answerable. Outcome: *we know what the rules are, where they live and what they affect.*
2. **Configurable** (later): expose parameters (thresholds, tolerances, lists) for controlled, testable change.
3. **Executable** (later): rules become machine-readable and callable as a shared service.

Rule types covered: Workflow, Calculation, Data Filtering, Control Gate, Decision, Exception & Recovery, Eligibility. Not every rule needs to reach level 3; maturity is tracked per rule.

## Direction from the Product lead (reviewer), 6 Dec 2026
- The overall approach is right. **Skip the "Developer PR" path (Loop B) for now.** It's needed later, not now.
- The UI is called **Fossils Studio**: **one UI with three logins**: **Runner**, **SME Reviewer**, **General**.
- Use **Abstract Syntax Trees**, as in the earlier AI Twin work.
- **Focus on the Rule Card schema, its Store, and producing cards cleanly and consistently from a given repository.**
- Use the agreed layout (`agents/`, `skills/`, `scripts/`, `store/`). Start with a few of the markdown files and Python scripts, test on standard repos, and adjust what doesn't work.
- A working (vibe-coded) solution is what tells us whether we're on the right path. The architecture pictures are for alignment and communication.

## What iteration 1 must show
1. A Runner registers the sample repo and starts a run in Fossils Studio.
2. The run produces draft Rule Cards that passed an automatic evidence check against the real code.
3. An SME approves, edits or rejects each card; rejected cards are fixed by the next run.
4. Anyone can search approved rules, see how they connect, and ask questions with cited answers.
5. Numbers: coverage, accuracy against a hand-written answer key, stability (two runs, same commit), and SME correction rate.

## The sample repository
**Gilded Rose (Python version)**: https://github.com/emilybache/GildedRose-Refactoring-Kata, commit `d6407909c73b2ba61bfa7568af0d9bdce1902fd5`, folder `python/`. MIT licence.
- **What it is:** a well-known practice exercise for changing legacy code. An inn's inventory program updates every item's `sell_in` (days left to sell) and `quality` once a night. The original developer has left. The logic is one method of nested `if`s with exact-name checks and guards.
- **Files in scope** (`python/**/*.py`, 6 files sorted by path; batch size 5):
  - batch 1: `gilded_rose.py` (46 lines, all the business logic), `tests/__init__.py` (empty), `tests/conftest.py` (empty), `tests/test_gilded_rose.py`, `tests/test_gilded_rose_approvals.py`
  - batch 2: `texttest_fixture.py` (a demo script)
- **Also in the repo:** `GildedRoseRequirements.md`, the written requirements (a stand-in for policy; used in the stretch milestone). The same program exists in Java, COBOL, PL/SQL and SQL folders, for later stacks.
- **How we run its real code:** `adapters/gilded_rose.py`. Inputs `item_name`, `sell_in`, `quality`; outputs `new_sell_in`, `new_quality`; one night per call.
- **How we score extraction:** `answer-keys/gilded-rose.yaml`. **Evaluation only; never shown to an agent.**
