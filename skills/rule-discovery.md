---
id: skill-rule-discovery
version: 1.2.0
used_by: [agents/extractor-agent.md]
---

# Skill: Rule discovery (what counts as a business rule, and how big one card is)

## Definition
A **business rule** is logic that defines or constrains a business decision, calculation, classification, validation or flow, and that a business owner would recognise, own and want to change.

## Include
- Decisions and classifications (approve, reject, route, assign a category).
- Calculations with business meaning (prices, fees, scores, quantities, dates that drive outcomes).
- Validations and limits that reflect policy (floors, caps, mandatory data, eligibility).
- Workflow and routing (which path, queue or step comes next).
- Exception handling with a business consequence (reject, default, park, retry with a business outcome).
- Rules held as data (lookup tables, code lists, mappings, hard-coded lists of names or codes).

## Exclude (record as `not_a_rule` with one of these reasons)
| Reason | Examples |
|---|---|
| `plumbing` | constructors that only store fields, getters/setters, connections, logging, retries with no business meaning |
| `presentation` | formatting numbers or text, building display strings, UI layout |
| `io` | reading or writing files, printing, serialisation |
| `test_or_fixture` | tests, demo scripts, sample data builders |
| `dead_code` | code that can never run (say why) |
| `duplicate_of:<card_ref>` | the same logic already captured by another card in this file |

## Every candidate gets a decision
The facts file lists every candidate (decision point, formula, constant, lookup). You must return exactly one disposition for each candidate ID: `rule` (with the `card_ref` that explains it), `not_a_rule` (with a reason above), or `covered_by_frozen` (with the approved rule ID). Missing dispositions fail the run.

## Granularity: one executable card per business decision
Every value the code computes is one of three kinds, and each kind has one treatment: **outputs** are computed by cards, **classifications** get their own card, and **intermediates** are written inside the cards that use them. Why: an SME approves each card on its own, so a card must say something the business owns (what an output becomes, or which case applies) and be checkable without opening other cards. Outputs and classifications are fixed by the code, so cards drawn along them come out the same from run to run and keep their IDs. An intermediate means nothing outside the cards that use it. If it is sometimes a card and sometimes not, the card count and the IDs change while the logic stays the same, and an SME has to review logic that didn't change.

1. **A card must be executable.** Given its inputs, and only within its `applies_when` scope, its logic fully determines every output it lists. If you can't write the logic so that it fully determines the output, the card is too small. Merge it with the code that finishes the job.
2. **Outputs are computed by cards, one card per decision per case.** Every value in `vocabulary.outputs` is computed by cards. When the code treats different kinds of thing differently (product types, customer segments, item categories), write one card per kind, each with an `applies_when`. Don't write one card per `if` statement.
3. **A change to an output that several cases share gets one card of its own.** When the same change to an output (the same step, adjustment or reset, whichever kind of thing it is) applies across several cases, write it once as its own card, with an `applies_when` for the cases where it applies. Don't repeat it in each case's card. This rule is about outputs only. A value shared by several cards that is not an output follows rule 4 if it is a classification, and rule 5 otherwise.
4. **A classification gets its own `Decision` card.** A classification is a value the code branches on to choose which case applies: the value that other cards test in their `applies_when`. When several cards use it, write it once as a card of type `Decision` (logic kind `classification`) that outputs the value, and make the cards that use it `depends_on` it.
5. **An intermediate is a `define`, not a card.** Any other value computed along the way, such as a flag, a threshold test or a partial result, is neither an output nor a classification. Don't make it a card. Write it as a `define` inside each card that uses it, even when several cards compute it the same way, and don't `depends_on` another card to get it.
6. **Cross-cutting limits are separate `invariant` cards.** Floors, caps and "never more than / never less than" constraints that hold for many kinds are written once as invariants, even when the per-kind cards also respect them.

## Choosing the rule type (pick the first that fits)
1. Rejects or blocks something, or enforces a limit or floor/cap → `ControlGate`
2. Decides whether something qualifies or is exempt → `Eligibility`
3. Handles a failure or abnormal case with a business outcome → `ExceptionRecovery`
4. Chooses a path, queue, approver or next step → `Workflow`
5. Selects, excludes or transforms a set of records → `DataFiltering`
6. Computes a number → `Calculation`
7. Picks one outcome or category from several → `Decision`

## Describe what the code does today
- Write what the code **does**, not what it should do. If behaviour looks wrong, record it under `exceptions` with an `sme_question`.
- Intended conditions the code doesn't check go in `logic.requires` with `"enforced": false`.
- Exact-match comparisons (for example an item name compared to one literal) are written exactly. Never generalise "name == 'X Deluxe'" into "X items".

## Use the repository's vocabulary
Use only the input and output names given in the `vocabulary` section of your input (the adapter's names), plus outputs of cards you depend on, plus your own `define` names. Never use code variable names that aren't in the vocabulary.
