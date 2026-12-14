---
id: skill-evidence-grounding
version: 1.1.0
used_by: [agents/extractor-agent.md]
implemented_by: scripts/check_evidence.py
---

# Skill: Evidence grounding (tying every card to real code)

## What you (the agent) provide
- `source.path`: the file path exactly as given.
- `source.symbol`: the enclosing function or method exactly as named in the facts file (`Class.method` or `function`).
- `source.lines`: the smallest line range that contains the whole rule, using the line numbers printed in the numbered source. It must sit inside the symbol's range.
- `covers_candidates`: the candidate IDs from the facts file that this card explains.
- `test_vectors[].inputs`: at least 3 input sets that exercise every `rules` line and the boundaries.
  Every vector gives a value for **every adapter input** in `vocabulary.inputs`, including inputs the
  card doesn't read. The check runs the real code on each vector, and the code needs all of its inputs.
  For an input the card doesn't read, pick any valid value from `vocabulary.domain`.

## What you never provide
- Hashes, commits or repo keys. Scripts compute them.
- Observed outputs. Scripts get them by running the real code through the adapter.
- Line numbers you didn't read in the numbered source.

## What the scripts check (`check_evidence.py`)
| Check | Fails when |
|---|---|
| E1 schema | the card doesn't validate against `rule-card.schema.json` |
| E2 location | the path isn't in the snapshot, the symbol isn't in the facts, or the lines fall outside the symbol |
| E3 candidates | a `covers_candidates` ID doesn't exist or lies outside `source.lines` |
| E4 notation | `logic` doesn't parse, or uses a name that isn't allowed (see `rule-notation.md`) |
| E5 dependencies | a `depends_on` entry doesn't resolve, or there is a cycle |
| E6 vectors | fewer than 3 vectors, or a vector leaves out an adapter input (even one the card doesn't read), uses unknown input names, or has wrong types |
| E7 behaviour | on any vector (yours, plus generated boundary and domain cases) the notation's result differs from the real code's observed output, or an invariant is false |

Span hash (computed by scripts): `sha256` of the source lines `start..end`, each line with trailing whitespace removed, joined with `\n`, UTF-8 encoded. Written as `sha256:<64 hex>`.

## When a check fails
The card comes back to you once with the failing checks and the first 5 mismatching cases (inputs, the code's output, your notation's output). Fix the card and resubmit. A card that fails twice is saved as `evidence_failed` for the Runner to inspect.
