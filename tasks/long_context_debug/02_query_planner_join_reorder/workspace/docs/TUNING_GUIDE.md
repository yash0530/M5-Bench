# QuerySmith Cost Tuning & Diagnostics Guide

## Reading Plan Trees

Use `querysmith.explain.format_logical_plan` and `format_physical_plan` to
inspect predicate placement, join tree shape, and estimated row counts.

## Common Optimizer Pitfalls

1. **Premature `LEFT -> INNER` Simplification**:
   A post-join `WHERE` filter referencing the nullable right-hand table can only
   collapse a `LEFT` join into an `INNER` join if the predicate is strictly
   null-rejecting (`is_null_rejecting(pred, right_cols) == True`). Anti-join
   patterns (`WHERE right.id IS NULL`) and default-value wrappers
   (`WHERE COALESCE(right.flag, 'N') = 'N'`) are **not** null-rejecting.

2. **Outer-Join Reordering Across Associativity Barriers**:
   Flattening `LEFT` joins into a multi-way `INNER` DP graph loses join direction
   and breaks outer row preservation. Only maximal contiguous `INNER`-join
   subtrees may enter `_dp_reorder_inner`.

3. **SQL `NULL` Semantics in Hash Joins**:
   Python dictionaries equate `(None,) == (None,)`. Physical `HashJoin` MUST
   exclude rows with `None` join-key components from hash matching so `HashJoin`
   agrees with `NestedLoopJoin` and `execute_logical`.
