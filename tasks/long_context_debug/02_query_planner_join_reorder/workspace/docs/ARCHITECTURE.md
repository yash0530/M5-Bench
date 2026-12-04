# QuerySmith Architecture

## 1. Data Model & Three-Valued Logic (3VL)

Rows are represented as `dict[str, Any]` keyed by qualified or unique column
names (e.g. `"orders.cust_id"` or `"cust_id"`). Missing/SQL `NULL` values are
represented by Python `None`.

### Three-Valued Truth Table

Every boolean expression evaluates to `True`, `False`, or `None` (`UNKNOWN`):
- Binary comparisons (`=`, `!=`, `<`, `<=`, `>`, `>=`): if either operand is
  `None`, the comparison evaluates to `None` (`UNKNOWN`).
- `And(a, b)`: `False` if either side is `False`; `True` if both are `True`;
  otherwise `None`.
- `Or(a, b)`: `True` if either side is `True`; `False` if both are `False`;
  otherwise `None`.
- `Not(a)`: `None` if `a is None`, else `not a`.
- `IsNull(a)` / `IsNotNull(a)`: ALWAYS returns strict `bool` (`True` or `False`),
  never `None`.
- `Coalesce(a, b, ...)`: returns the first non-`None` argument (or `None` if all
  arguments evaluate to `None`).

In `Filter` and `Join` `ON` predicates, only `True` passes; both `False` and
`None` (`UNKNOWN`) are rejected!

## 2. Join Semantics

QuerySmith supports four join types:

- `JoinType.INNER`: pairs `(l, r)` where `on(l ∪ r) is True`.
- `JoinType.LEFT`: all `INNER` matches, PLUS for any `l` with zero matches,
  `(l ∪ {c: None for c in right_cols})`.
- `JoinType.SEMI`: rows `l` from left for which at least one `r` satisfies
  `on(l ∪ r) is True` (output schema = `left` schema only).
- `JoinType.ANTI`: rows `l` from left for which zero `r` satisfy
  `on(l ∪ r) is True` (output schema = `left` schema only).

Notice that because `None = None` evaluates to `None` (UNKNOWN) under 3VL,
**an equi-join `l.k = r.k` MUST NEVER match a row where `l.k is None` or
`r.k is None`!** In `HashJoin`, both build and probe phases must ignore `None`
key tuples; for `JoinType.LEFT` / `JoinType.ANTI`, a left row with a `None`
join key simply finds zero matches (emitting NULL-padded right columns for
`LEFT`, or passing through for `ANTI`).

## 3. Optimizer Pipeline (`planner.optimize`)

```
LogicalPlan
  │
  ▼  1. Predicate Pushdown (pushdown.py)
  │     Split AND conjuncts, push down past Filter/Project/Join where sound,
  │     and convert LEFT -> INNER only when predicate rejects nulls on right.
  ▼  2. Join Reordering (reorder.py)
  │     Cost-based DP join ordering within reorderable INNER-join subtrees,
  │     strictly respecting LEFT/SEMI/ANTI algebraic barriers.
  ▼  3. Projection Pruning (pushdown.py)
  │     Strip unused columns while preserving join/filter dependencies.
  ▼  4. Physical Plan Selection (planner.py)
        Pick HashJoin vs NestedLoopJoin using catalog cardinality & equi-keys.
```
