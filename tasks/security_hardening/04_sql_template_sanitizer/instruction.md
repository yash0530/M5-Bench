# sqlsafebuild — Hardened Parameterized SQLite3 Query Builder

You are working in the `sqlsafebuild` repository (current directory): a Python
3.12 stdlib-only library for building and executing safe parameterized `sqlite3`
`SELECT` queries with schema-enforced identifier, JSON-path, LIKE, and
`ORDER BY` hardening.

## Problem & Security Findings

The current implementation in `src/sqlsafebuild/builder.py` passes basic smoke
tests on simple `SELECT` queries, but fails security audit checks across four
SQL injection vulnerability classes when tested against real in-memory
`sqlite3`:

1. **Comment injection & stacked-query smuggling**: Identifier, JSON-path, and
   `ORDER BY` inputs containing `--`, `/*`, `*/`, `;`, or NUL bytes are
   interpolated into generated SQL.
2. **Identifier quote escaping & missing allowlisting**: `quote_identifier()`
   wraps identifiers in `"..."` without escaping embedded `"` characters or
   enforcing identifier syntax and `TablePolicy` allowlists.
3. **JSON-path & LIKE wildcard injection**: `where_json_eq()` interpolates
   unvalidated `json_path` strings directly into SQL instead of validating
   JSON-path grammar/allowlists and binding the path as a `?` parameter;
   `escape_like()` / `where_like()` fail to escape `\`, `%`, and `_` with
   `ESCAPE '\'`.
4. **`ORDER BY` expression smuggling**: `order_by()` interpolates raw column
   names and sort directions, allowing `CASE WHEN ...` blind extraction,
   subqueries, and multi-column/comment smuggling.

Read `README.md` for the full specification of `TablePolicy`, `BuiltQuery`,
`SafeSelectBuilder`, `validate_identifier`, `quote_identifier`,
`validate_json_path`, `escape_like`, `execute_select`, and the exception
hierarchy.

## What to do

1. Fix `src/sqlsafebuild/builder.py` (using Python 3.12 stdlib only) to
   remediate all vulnerability classes while keeping valid queries working
   against `sqlite3`.
2. Add a regression test file under `tests/` that **fails on the initial code
   and passes with your fix**, exercising the public API (`sqlsafebuild`) only.

## Constraints

- Do not modify `pyproject.toml` or `README.md`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
