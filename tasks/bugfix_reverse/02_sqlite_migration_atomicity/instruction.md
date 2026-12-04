# migrakit — failed migrations leave the database half-migrated

You are working in the `migrakit` repository (current directory), the tiny
SQLite migration runner used by the billing service.

## Incident

Last night's deploy shipped a migration with a typo in its final statement.
`python -m migrakit up` failed as expected, but after the file was corrected,
re-running it crashed with `table audit_log already exists`. On-call had to
hand-edit the production database. The tables, indexes and seed rows created by
the statements *before* the failing one had been persisted, even though the
migration was never recorded in `schema_migrations`.

The README already documents the contract: every migration is atomic (all of
its schema/data changes plus its ledger row, or nothing), the connection is left
usable after a failure, earlier migrations from the same run stay applied,
`-- migrakit:no-transaction` migrations (e.g. `VACUUM`) keep working, and
`migrate()` must behave the same for paths and for `sqlite3.Connection`
objects with any `isolation_level` (including autocommit `None`). Migration
files legitimately contain triggers (`BEGIN … END;`) and string literals with
semicolons.

## What to do

1. Fix the root cause in `src/migrakit/` so the documented contract holds.
2. Add a regression test to the repository test suite under `tests/` that
   **fails on the current code and passes with your fix**. Exercise the public
   API (`migrakit.migrate`, `applied`, `status`, `MigrationError`, …) and the
   existing fixtures in `tests/conftest.py`; don't test private helpers or names
   you introduce.

## Constraints

- Do not delete, skip, or weaken existing tests; the existing suite must keep
  passing.
- Do not modify `pyproject.toml`, `README.md`, `tests/conftest.py`, or anything
  under `db/` (the production migrations). Don't add new `conftest.py` files.
- Only files under `src/` and `tests/` may change. Leave no scratch files or
  database files behind.
