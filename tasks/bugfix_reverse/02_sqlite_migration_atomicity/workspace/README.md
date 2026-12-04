# migrakit

Minimal SQLite schema migrations for the billing service.

```
python -m migrakit up     app.sqlite3 db/migrations
python -m migrakit status app.sqlite3 db/migrations
```

* Files are `NNNN_name.sql`, applied in numeric order and recorded in
  `schema_migrations` with a checksum (editing an applied file is an error).
* **Each migration is atomic**: if any statement fails, none of that
  migration's changes (schema or data) and no ledger row are persisted, and the
  database connection is left usable (no dangling transaction). Earlier
  migrations from the same run stay applied, so the next run resumes at the
  failed one.
* A migration whose first non-blank line is `-- migrakit:no-transaction` runs
  outside a transaction (for `VACUUM` and friends) and is therefore *not*
  atomic.
* `migrate()` accepts a path or an existing `sqlite3.Connection` (any
  `isolation_level`, including autocommit `None`).
