# QuerySmith #319 — Unsound Outer-Join Pushdown, Reordering & NULL Hash-Join Mismatch

You are working in the `querysmith` repository (current directory): a cost-based
relational query planner and in-memory execution engine with SQL three-valued
`NULL` logic.

## Problem Report

Queries combining `LEFT` outer joins, `NULL`-sensitive filters (`IS NULL`,
`COALESCE`, `NOT`), mixed `INNER` + `LEFT` join trees, and nullable equi-join
keys produce wrong results after optimization (`execute_physical(optimize(plan, catalog), db)`
diverges from `execute_logical(plan, db)`):

1. **Unsound predicate pushdown across `LEFT` joins**:
   - Post-join `Filter` predicates referencing only the nullable right side are
     pushed down and collapse `LEFT` to `INNER` even when the predicate is NOT
     null-rejecting (e.g. `IS NULL`, `COALESCE(...) = 0`, `NOT (r.col IS NOT NULL)`).
   - Left-only predicates inside a `LEFT` join's `ON` clause are erroneously
     pushed into the left input, dropping unmatched left rows.
2. **Outer-join barrier violation in join reordering**:
   - `reorder_joins` flattens `LEFT` joins into the multi-way `INNER`-join DP
     group, reordering or flipping outer joins across associativity barriers.
3. **`HashJoin` vs `NestedLoopJoin` `NULL` key mismatch**:
   - `HashJoin` indexes and probes `None` equi-join keys directly in Python
     dicts, falsely matching `NULL = NULL` instead of obeying SQL 3VL semantics.

## Where the Spec Lives

Read the architecture and optimizer specifications before editing:
- `docs/ARCHITECTURE.md`
- `docs/OPTIMIZER_RULES.md`
- `docs/TUNING_GUIDE.md`
- `specs/tpch_mini_catalog.json`

## What to Do

1. Fix all root causes across `src/querysmith/` so `execute_physical(optimize(plan, catalog), db)`
   matches `execute_logical(plan, db)` for all valid plans while preserving
   cost-based `INNER`-join DP reordering and existing tests.
2. Add a regression test file under `tests/` (exercising the public `querysmith`
   API only) that **fails on the current buggy repository and passes with your fix**.

## Constraints

- Do not delete, skip, or weaken any existing test; the existing suite must
  continue to pass.
- Do not modify `pyproject.toml`, `README.md`, `docs/`, or `specs/`; do not add
  `conftest.py` or scratch files.
- Only files under `src/` and `tests/` may be added or modified.
