# RUNBOOK — inventory DB v3 → v4 (unique SKUs, enforced FKs)

Status: APPROVED (data-eng review 2026-12-02). This document is the spec for
`tools/migrate.py`; deviations need a new review.

## 0. Context

`data/inventory.db` was pulled off `picker-03` after the host crashed at
09:41 UTC on 2026-12-01. The picker service was writing in WAL mode and was
killed before a checkpoint, so **the last hour of committed orders exists only
in `data/inventory.db-wal`**. Losing that file loses real customer orders.
The copy also shows index damage (`PRAGMA integrity_check` is not `ok`).

## 1. Tool contract

    python3 tools/migrate.py DB_PATH --report REPORT_JSON [--migrations DIR]

* Applies every `migrations/NNN_*.sql` with `NNN` greater than
  `PRAGMA user_version`, in ascending order.
* Must work on any copy of a v3 database in this state (ops will run it on the
  other pickers' copies too), and be **idempotent**: on a database that is
  already at the latest version it changes nothing, writes the report, and
  exits 0.
* Exits non-zero (and leaves the database unmodified) on any failure.

## 2. Safety requirements

1. Never delete, truncate or ignore `-wal` / `-shm` files. Committed WAL
   transactions must end up in the migrated database.
2. Before changing anything, write a consistent snapshot of the **current
   logical database (including WAL content)** to `DB_PATH + ".bak"`
   (e.g. with the SQLite online-backup API; a plain file copy of the main
   file is not a consistent snapshot). Only do this when there is at least
   one migration to apply.
3. Run `PRAGMA integrity_check`. If every reported problem refers to an index
   (`... index <name>`), `REINDEX` exactly those indexes and re-check; if
   anything else is damaged, or the re-check is not `ok`, abort.
4. The section-3 data fix and all pending migrations run in **one**
   transaction; any error rolls everything back.
5. After committing: `PRAGMA foreign_key_check` returns no rows,
   `PRAGMA integrity_check` is `ok`, and the database is switched to
   `journal_mode=DELETE` so that no `-wal`/`-shm` file remains next to it.

## 3. Data fix required before 004 (same transaction)

Migration 004 adds `UNIQUE` + `CHECK (sku = upper(trim(sku)))` on
`products.sku` and enforced foreign keys + `CHECK (qty > 0)` on
`order_items`. Existing rows violate these, so first:

**3a. Merge duplicate SKUs.** Group products by `upper(trim(sku))` (SQLite
semantics: `trim` strips spaces, `upper` is ASCII). In each group the product
with the **lowest `id`** survives:

* its `sku` becomes the canonical `upper(trim(sku))`;
* its `qty_on_hand` becomes the **sum** of `qty_on_hand` across the group;
* its `name` and `created_at` are kept unchanged;
* every `order_items.product_id` pointing at another member of the group is
  re-pointed to the survivor; the other members are deleted.

Products that are alone in their group still get their `sku` canonicalised.

**3b. Quarantine bad order items.** Create

```sql
CREATE TABLE quarantine_order_items (
    id               INTEGER PRIMARY KEY,
    order_id         INTEGER NOT NULL,
    product_id       INTEGER NOT NULL,
    qty              INTEGER NOT NULL,
    unit_price_cents INTEGER NOT NULL,
    reason           TEXT    NOT NULL
        CHECK (reason IN ('missing_product', 'missing_order', 'non_positive_qty'))
);
```

and **move** (insert with the same `id` and values, then delete from
`order_items`) every order item — evaluated after 3a — whose product does
not exist, whose order does not exist, or whose `qty <= 0`. `reason` is the
first that applies, in the order `missing_product`, `missing_order`,
`non_positive_qty`.

`orders` and `audit_log` rows are never modified or deleted.

## 4. Report (`REPORT_JSON`)

```json
{
  "user_version_before": 3,
  "user_version_after": 4,
  "reindexed_indexes": ["idx_example"],
  "duplicate_products_merged": 0,
  "order_items_repointed": 0,
  "order_items_quarantined": {"missing_product": 0, "missing_order": 0, "non_positive_qty": 0},
  "row_counts": {"products": 0, "orders": 0, "order_items": 0, "quarantine_order_items": 0}
}
```

* `reindexed_indexes` — sorted names of the indexes rebuilt in step 2.3.
* `duplicate_products_merged` — number of product rows deleted by 3a.
* `order_items_repointed` — number of `order_items` rows whose `product_id`
  was changed by 3a.
* `row_counts` — counts in the final database (`0` for a missing table).
* On an idempotent no-op run: before == after, empty list, zero counters,
  current row counts.

## 5. Deliverables for this incident

1. A fixed `tools/migrate.py` meeting sections 1–4.
2. `data/inventory.db` migrated to v4 in place, with
   `data/recovery_report.json` written by the tool, and the `.bak` snapshot.
