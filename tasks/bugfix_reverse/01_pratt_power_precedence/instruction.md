# calcsheet #412 — `**` and unary minus evaluate with the wrong precedence

You are working in the `calcsheet` repository (current directory): a small
formula language the pricing team uses for per-SKU price adjustments.

## Bug report

Analysts prototype formulas in Python notebooks and paste them into calcsheet.
Some of them come out wrong:

```python
>>> import calcsheet
>>> calcsheet.evaluate("-2 ** 2")       # Python: -4
4
>>> calcsheet.evaluate("2 ** 3 ** 2")   # Python: 512
64
```

The README promises that precedence and associativity of `+ - * / % **` and
prefix `+ -` follow Python's expression grammar. Formulas are persisted in the
normalized form produced by `calcsheet.to_source()`, which must stay the
**minimal-parentheses** rendering, and `parse(to_source(tree)) == tree` must
hold for every tree — stored formulas must not silently change meaning.

## What to do

1. Fix the root cause in `src/calcsheet/` so evaluation, parsing and
   normalization all follow the documented semantics.
2. Add a regression test to the repository test suite under `tests/` that
   **fails on the current code and passes with your fix**. Exercise the public
   API only (`calcsheet.parse`, `calcsheet.evaluate`, `calcsheet.to_source`,
   node classes) — don't test private helpers or names you introduce.

## Constraints

- Do not delete, skip, or weaken any existing test; the existing suite must
  keep passing.
- Do not modify `pyproject.toml` or `README.md`; don't add `conftest.py` files.
- Only files under `src/` and `tests/` may change. Leave no scratch files.
