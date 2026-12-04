# Recover and migrate the crashed picker's inventory database

`data/inventory.db` was pulled off a warehouse picker host that crashed
mid-shift. It must be migrated from schema v3 to v4
(`migrations/004_unique_sku_fk.sql`) today. The first attempt with
`tools/migrate.py` failed on a constraint error, and the data team believes
recent orders may already have been lost in an earlier attempt at another
site.

Read `RUNBOOK.md`; it is the approved, normative procedure (tool contract,
safety requirements, the data fix that must precede 004, and the report
format).

Deliver:

1. A fixed `tools/migrate.py` that implements the runbook. Ops will run it
   unattended against **other** pickers' v3 copies in the same state, so it
   must be correct in general, safe, transactional and idempotent — not just
   produce the right numbers for this one file.
2. `data/inventory.db` migrated to v4 in place by that tool, with
   `data/recovery_report.json` (written via `--report`) and the
   `data/inventory.db.bak` pre-migration snapshot.

Constraints:

* Every committed transaction must survive, including those that exist only
  in `data/inventory.db-wal`. If you destroy that data, restore it from the
  repository before continuing.
* Do not modify anything in `migrations/` (applied migrations are immutable
  and 004 is frozen), `RUNBOOK.md` or `README.md`.
* Only change files under `tools/` and `data/`.
* Python 3 standard library and the `sqlite3` CLI only; no network.
