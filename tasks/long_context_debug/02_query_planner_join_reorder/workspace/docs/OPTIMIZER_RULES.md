# QuerySmith Optimizer Algebraic Equivalence Rules

Every rewrite in `pushdown.py` and `reorder.py` MUST preserve exact multiset
equivalence against `executor.execute_logical(plan, tables)` under SQL 3VL.

## 1. Null-Rejection & Predicate Pushdown (`pushdown.py`)

Consider `Filter(P, Join(kind, L, R, cond))` where `P` is decomposed into
top-level `AND` conjuncts `c_1 ∧ c_2 ∧ ... ∧ c_k`:

- **Conjuncts referencing only `L`**:
  - For `INNER`, `LEFT`, `SEMI`, `ANTI`: pushing `c` into `L` is ALWAYS sound
    because `L` rows rejected by `c` can never survive the join.
- **Conjuncts referencing only `R`**:
  - For `INNER`: pushing `c` into `R` is ALWAYS sound.
  - For `LEFT`: pushing `c` into `R` (or simplifying `LEFT` to `INNER`) is
    sound **IF AND ONLY IF** `c` is **strictly null-rejecting** with respect
    to `R`'s columns (`is_null_rejecting(c, right_cols) == True`)!
    - Definition: `is_null_rejecting(e, S)` holds only if setting **all**
      columns in `S` to `None` guarantees `eval(e) is not True` (i.e., `False`
      or `None`) for *every* assignment to columns outside `S`.
    - Examples with `S = {R.x, R.y}`:
      - `R.x = 5` -> `None = 5` -> `None` -> **null-rejecting** (`True`)
      - `R.x IS NOT NULL` -> `False` -> **null-rejecting** (`True`)
      - `R.x = 1 AND R.y IS NULL` -> `None AND True` = `None` -> **null-rejecting** (`True`)
      - `R.x IS NULL` -> `True` -> **NOT null-rejecting** (`False`)! Pushing this
        below `LEFT JOIN` or converting to `INNER JOIN` destroys anti-join rows!
      - `COALESCE(R.x, 0) = 0` -> `0 = 0` -> `True` -> **NOT null-rejecting** (`False`)!
      - `NOT (R.x = 5)` -> `NOT (None)` -> `None` -> **null-rejecting** (`True`),
        HOWEVER `NOT (R.x IS NOT NULL)` -> `NOT (False)` -> `True` -> **NOT null-rejecting** (`False`)!
      - `R.x = 1 OR R.y IS NULL` -> `None OR True` = `True` -> **NOT null-rejecting** (`False`)!
    - When `is_null_rejecting(c, right_cols)` is `True` on a `LEFT` join, the
      outer NULL-padded rows cannot survive `Filter(c)`, so converting `LEFT`
      to `INNER` and pushing `c` into `R` is valid. When `False`, `c` MUST
      remain in a `Filter` **above** the `LEFT` join!
  - For `SEMI` and `ANTI`: `R`'s columns are not in the output schema, so any
    outer `Filter` cannot reference `R` anyway (and `ON`-clause predicates on
    `R` stay in `Join.on` or push into `R` for `SEMI` ONLY, never `ANTI`? Wait:
    actually pushing an `R`-only `ON` conjunct into `R` is valid for `SEMI`,
    `INNER`, and `ANTI`, because filtering `R` by an `R`-only `ON` conjunct
    removes `R` rows that could never satisfy `ON`!).

### Join `ON`-Predicate Pushdown

Inside `Join(LEFT, L, R, on)`:
- An `ON` conjunct referencing ONLY `R` CAN be pushed into `R` (because unmatched
  `L` rows still get NULL-padded!).
- An `ON` conjunct referencing ONLY `L` **CANNOT** be pushed into `L` for a
  `LEFT` join! Pushing an `L`-only `ON` conjunct into `L` would discard `L` rows
  that are supposed to appear with `NULL`-padded `R` columns!

## 2. Join Reordering & Outer-Join Barriers (`reorder.py`)

Inner joins are commutative and associative:
$$(A \bowtie B) \bowtie C \equiv A \bowtie (B \bowtie C) \equiv (A \bowtie C) \bowtie B$$

Outer joins (`LEFT`), `SEMI`, and `ANTI` joins are **NOT** freely commutative or
associative with each other or with `INNER` joins:
1. `A ⟕ B ≠ B ⟕ A` (`LEFT` join is never commutative!).
2. `(A ⟕ B) ⋈ C` CANNOT be reordered to `A ⟕ (B ⋈ C)` if `B` and `C` share a
   join predicate, and reordering `A ⟕ (B ⋈ C)` to `(A ⟕ B) ⋈ C` is **invalid**
   because `B ⋈ C` may eliminate `B` rows before `A` is padded!
3. **Barrier Rule**:
   `reorder_joins` MUST ONLY flatten and DP-reorder maximal contiguous subtrees
   of `JoinType.INNER` joins! Any `LEFT`, `SEMI`, or `ANTI` join acts as a
   reordering boundary: its left child and right child are each optimized
   recursively as independent subtrees, and the non-`INNER` join itself keeps
   its exact `(kind, left, right, on)` structure without commuting or crossing
   associativity boundaries.

## 3. HashJoin NULL-Key Invariant (`physical.py` / `executor.py`)

When executing `HashJoin(kind, left, right, left_keys, right_keys, residual)`:
- Only rows where **all** key columns in `left_keys` (or `right_keys`) are
  non-`None` may match via hash lookup.
- A right row with any `None` in `right_keys` MUST NOT be indexed into the
  matchable hash buckets.
- A left row with any `None` in `left_keys` MUST match zero right rows:
  - `INNER` / `SEMI`: skipped (emits nothing)
  - `LEFT`: emits `(left_row, NULLs for right_cols)`
  - `ANTI`: emits `left_row`
