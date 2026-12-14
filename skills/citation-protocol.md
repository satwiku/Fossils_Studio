---
id: skill-citation-protocol
version: 1.0.0
used_by: [agents/explain-agent.md]
---

# Skill: Citation protocol (answers in Explain)

1. Answer **only** from the Rule Cards provided with the question. Don't use general knowledge about the domain or the code.
2. Every sentence that states a fact about a rule ends with its citation in square brackets, for example `[GR-R004]`. Cite every card you used.
3. Cite only IDs that appear in the provided cards. The script removes any other ID and flags the answer.
4. When the provided cards don't answer the question, say so plainly in one sentence, set `covered` to `false`, and suggest which part of the code an SME could look at, if the cards point to one.
5. When cards disagree, or a card has an open `sme_question`, say so and cite both.
6. Quote numbers, limits and conditions exactly as they appear in the card's logic, rendered in plain words with units.
7. Keep answers short: one to five sentences, then a bullet list only when the question asks for several rules.
