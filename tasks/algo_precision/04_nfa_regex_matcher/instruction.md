# nfaregex — Linear-Time Thompson NFA Regex Engine

You are working in the `nfaregex` repository (current directory): a Python
regular-expression matching library.

## Problem & Bug Report

The current implementation in `src/nfaregex/matcher.py` uses a naive recursive
backtracking matcher. It passes basic smoke tests, but fails on ReDoS inputs
and subtle syntax/semantics edge cases:

1. **Exponential backtracking (ReDoS)**:
   - Patterns such as `(a+)+b`, `(a|a)+b`, and `([a-z]+)+!` blow up
     exponentially on non-matching inputs like `"a" * 24 + "c"` instead of
     running in guaranteed $O(|\text{text}| \cdot |\text{pattern}|)$ time.
2. **Nullable quantifier recursion**:
   - Patterns like `(a*)*b` or `(a|)*` can enter infinite recursion / hit
     `RecursionError` in the backtracking engine.
3. **Character class and wildcard bugs**:
   - `.` incorrectly matches `"\n"`.
   - Character classes containing `^` after the first character (e.g. `[a-z^]`),
     leading `]` (e.g. `[]a]`, `[^]a]`), or trailing `-` (`[a-]`) are parsed
     incorrectly.
   - `search()` and `match()` do not properly handle inline anchors (`^`, `$`)
     or linear-time single-pass substring scanning.

Read `README.md` for the full regex grammar and API specification.

## What to do

1. Replace the matcher in `src/nfaregex/matcher.py` with an exact Thompson NFA
   compiler and simulator (Python 3.12 stdlib only — **do not** wrap Python's
   backtracking `re` module!) with guaranteed $O(|\text{text}| \cdot |\text{pattern}|)$
   runtime for `fullmatch`, `match`, and `search`.
2. Add a regression test file under `tests/` that **fails on the initial code
   and passes with your fix**, exercising the public API (`nfaregex`) only.

## Constraints

- Do not modify `pyproject.toml` or `README.md`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
