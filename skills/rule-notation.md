---
id: skill-rule-notation
version: 1.1.0
used_by: [agents/extractor-agent.md, agents/explain-agent.md]
implemented_by: scripts/notation.py
---

# Skill: Rule notation (how to write a card's `logic`)

The `logic` block is written in a small, safe expression language that looks like Python expressions, using **business names** only. `scripts/notation.py` parses it, rejects anything outside the allowed syntax, evaluates it on test vectors, and renders it for people (`*` → ×, `/` → ÷, `and` → AND, `<=` → ≤, `in` → ∈).

## Allowed
- Numbers, strings in single quotes, `True`, `False`, `None`
- `+ - * / // % **`, unary `-`, `not`
- `== != < <= > >=`, `in`, `not in`, lists like `['a', 'b']`
- `and`, `or`, brackets
- Conditional value: `a if condition else b`
- Functions: `min max abs round floor ceil len sum`

## Not allowed
Attribute access (`x.y`), indexing (`x[0]`), any other function call, assignments, lambdas, comprehensions, imports. If you need a value at a position (for example "the final year"), give it its own business name as an input or output.

## The four kinds of logic

### calculation: outputs are formulas
```json
{"kind": "calculation",
 "applies_when": "<optional predicate>",
 "define": {"subtotal": "<expr>"},
 "result": {"<output_name>": "<expr>"}}
```

### decision: ordered WHEN lines
```json
{"kind": "decision", "hit_policy": "first",
 "applies_when": "<optional predicate>",
 "rules": [
   {"when": "<predicate>", "then": {"<output>": "<expr>"}},
   {"when": "<predicate>", "then": {"<output>": "<expr>"}},
   {"otherwise": true,     "then": {"<output>": "<expr>"}}]}
```
- `hit_policy: first` means the first line whose `when` is true wins, like if/elif/else. Use it when translating if/elif chains, and keep the code's order.
- `hit_policy: unique` means at most one line may be true. Use it only when the conditions are mutually exclusive.
- Always end with an `otherwise` line, unless the conditions provably cover every case.

### classification: a decision whose output is a category
Same shape as `decision`. Use short snake_case category values in single quotes, for example `'premium'`, `'standard'`.

### invariant: a condition that is always true after the code runs
```json
{"kind": "invariant", "holds": "<predicate using inputs and observed outputs>"}
```
Write it so that it's true for every case the code produces, including today's edge-case behaviour (for example "`balance < 0 or new_balance >= 0`" when a negative starting balance is left alone).

## Names you may use
1. The adapter's input names (from `vocabulary.inputs`).
2. Outputs of cards listed in `depends_on`. They are evaluated first.
3. Names created in your own `define`. The order you write them in doesn't matter: they are evaluated in dependency order, each after the defines it reads. A define may not read itself, directly or through other defines, and may read only names from this list.
4. Your card's `parameters` by name.
5. For invariants only: the adapter's output names (the observed results).

## Translating code into notation
| In the code | In the notation |
|---|---|
| `if a > b:` / `elif` / `else` | `rules` lines in the same order, `hit_policy: first`, `otherwise` for `else` |
| `a and b`, `a or b`, `not a` | `and`, `or`, `not` |
| nested `if` inside `if` | combine with `and`, or use `applies_when` for the outer condition |
| a guard like `if x < limit: x = x + 1`, repeated | fold into one formula, for example `min(x + 2, limit)`, then **check it** on the boundary cases |
| a counter changed in several steps | compute the end-of-step value directly; keep the step order in mind |
| a hard-coded number with business meaning | a `parameters` entry referenced by name |
| comparisons that happen after a value was changed earlier in the code | rewrite them in terms of the *starting* inputs (for example `balance = balance - fee` followed by `if balance < 0` becomes `balance - fee < 0`), and say so in `notes` |

## When the code raises an error
If today's code raises an exception for some inputs, give each affected output the value `'error:<ExceptionType>'` on that line, for example `{"when": "quantity == 0", "then": {"unit_price": "'error:ZeroDivisionError'"}}`. The check counts those cases as matching only when the real code raises exactly that exception type. Record the situation under `exceptions` as well.

## Self-check before you submit
- Walk each test vector through the code by hand, then through your notation. They must give the same result.
- Include at least one vector per `rules` line, plus each boundary (the constant, one below and one above).
- The scripts will run the real code and your notation on many more cases. Any mismatch sends the card back to you.
