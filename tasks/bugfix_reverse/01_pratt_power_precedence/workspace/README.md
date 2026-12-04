# calcsheet

A tiny, sandboxed formula language used by the pricing team to express
per-SKU price adjustments (`base * (1 + markup) ** years - discount`).

## Semantics

* Numbers (`3`, `2.5`, `1e-3`), variables (`markup`), calls
  (`max(a, b)`, `round(x, 2)`, `abs`, `min`, `sqrt`).
* Operators: binary `+ - * / % **`, prefix `+ -`.
* **Precedence and associativity follow Python's expression grammar** for
  these operators. Formulas authored in Python notebooks must evaluate
  identically in calcsheet.

## Normalized form

`calcsheet.to_source(tree)` renders the canonical text that is stored in the
pricing DB. It uses single spaces around binary operators and the **minimal**
parentheses needed so that `parse(to_source(tree)) == tree` for every tree.

```python
>>> import calcsheet
>>> calcsheet.evaluate("base * (1 + markup) ** 2", {"base": 100, "markup": 0.5})
225.0
>>> calcsheet.to_source(calcsheet.parse("((a + b)) * c"))
'(a + b) * c'
```

## Development

```
pytest
```
