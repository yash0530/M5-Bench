# inventory-db

SQLite store behind the warehouse picking service.

* `data/` — database files recovered from `picker-03` (see RUNBOOK.md §0).
* `migrations/` — schema migrations, tracked via `PRAGMA user_version`.
  Applied migrations are immutable; `004` is reviewed and frozen.
* `tools/migrate.py` — migration runner.
* `RUNBOOK.md` — the approved v3 → v4 procedure (normative).

Requires only python3 (stdlib `sqlite3`) and optionally the `sqlite3` CLI.
