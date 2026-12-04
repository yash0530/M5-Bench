#!/usr/bin/env bash
# Oracle: rewrite tools/migrate.py per RUNBOOK.md (keep the WAL, backup-API
# snapshot, REINDEX index-only damage, merge duplicate SKUs + quarantine bad
# order items + apply 004 in one transaction, switch to journal_mode=DELETE),
# then run it on the incident database.
set -euo pipefail
cat > tools/migrate.py <<'PYEOF'
#!/usr/bin/env python3
"""Inventory DB migration runner (RUNBOOK.md is the spec).

usage: migrate.py DB_PATH --report REPORT_JSON [--migrations DIR]

* never deletes -wal/-shm files: committed transactions may live only in the WAL
* takes a consistent pre-migration snapshot with the sqlite backup API
* repairs index-only damage reported by integrity_check (REINDEX)
* applies the section-3 data fix + pending migrations in ONE transaction
* leaves the database in rollback-journal (DELETE) mode with no WAL
* idempotent: on an up-to-date database it changes nothing and exits 0
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

DEFAULT_MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"

QUARANTINE_DDL = """CREATE TABLE IF NOT EXISTS quarantine_order_items (
    id               INTEGER PRIMARY KEY,
    order_id         INTEGER NOT NULL,
    product_id       INTEGER NOT NULL,
    qty              INTEGER NOT NULL,
    unit_price_cents INTEGER NOT NULL,
    reason           TEXT    NOT NULL
        CHECK (reason IN ('missing_product', 'missing_order', 'non_positive_qty'))
)"""

REASONS = ("missing_product", "missing_order", "non_positive_qty")


def split_sql(script: str):
    stmts, buf = [], ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            stmts.append(buf.strip())
            buf = ""
    rest = "\n".join(l for l in buf.splitlines() if l.strip() and not l.strip().startswith("--"))
    if rest.strip():
        raise SystemExit("unterminated SQL statement in migration: %r" % rest[:80])
    return stmts


def pending_migrations(mig_dir: Path, current: int):
    out = []
    for p in sorted(mig_dir.glob("[0-9][0-9][0-9]_*.sql")):
        n = int(p.name[:3])
        if n > current:
            out.append((n, p))
    return out


def integrity(conn):
    return [r[0] for r in conn.execute("PRAGMA integrity_check")]


def repair_indexes(conn):
    rows = integrity(conn)
    if rows == ["ok"]:
        return []
    names = set()
    for msg in rows:
        m = re.search(r"\bindex ([A-Za-z_][A-Za-z0-9_]*)", msg)
        if not m:
            raise SystemExit("integrity_check reports non-index damage, refusing to continue: %s" % msg)
        names.add(m.group(1))
    for name in sorted(names):
        conn.execute('REINDEX "%s"' % name)
    rows = integrity(conn)
    if rows != ["ok"]:
        raise SystemExit("integrity_check still failing after REINDEX: %s" % rows[:5])
    return sorted(names)


def fix_data(conn):
    conn.execute(QUARANTINE_DDL)
    groups = {}
    for pid, canon in conn.execute("SELECT id, upper(trim(sku)) FROM products ORDER BY id"):
        groups.setdefault(canon, []).append(pid)
    merged = repointed = 0
    for canon, ids in groups.items():
        keep, dups = ids[0], ids[1:]
        if dups:
            marks = ",".join("?" * len(dups))
            total = conn.execute(
                "SELECT SUM(qty_on_hand) FROM products WHERE id IN (?,%s)" % marks, [keep] + dups
            ).fetchone()[0]
            repointed += conn.execute(
                "UPDATE order_items SET product_id = ? WHERE product_id IN (%s)" % marks, [keep] + dups
            ).rowcount
            conn.execute("DELETE FROM products WHERE id IN (%s)" % marks, dups)
            conn.execute("UPDATE products SET qty_on_hand = ? WHERE id = ?", (total, keep))
            merged += len(dups)
        conn.execute("UPDATE products SET sku = ? WHERE id = ? AND sku <> ?", (canon, keep, canon))
    conn.execute(
        """INSERT INTO quarantine_order_items (id, order_id, product_id, qty, unit_price_cents, reason)
           SELECT oi.id, oi.order_id, oi.product_id, oi.qty, oi.unit_price_cents,
                  CASE WHEN p.id IS NULL THEN 'missing_product'
                       WHEN o.id IS NULL THEN 'missing_order'
                       ELSE 'non_positive_qty' END
             FROM order_items oi
             LEFT JOIN products p ON p.id = oi.product_id
             LEFT JOIN orders   o ON o.id = oi.order_id
            WHERE p.id IS NULL OR o.id IS NULL OR oi.qty <= 0"""
    )
    conn.execute("DELETE FROM order_items WHERE id IN (SELECT id FROM quarantine_order_items)")
    quarantined = {r: 0 for r in REASONS}
    for reason, n in conn.execute("SELECT reason, count(*) FROM quarantine_order_items GROUP BY reason"):
        quarantined[reason] = n
    return merged, repointed, quarantined


def row_counts(conn):
    out = {}
    for t in ("products", "orders", "order_items", "quarantine_order_items"):
        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()
        out[t] = conn.execute('SELECT count(*) FROM "%s"' % t).fetchone()[0] if exists else 0
    return out


def migrate(db_path: str, report_path: str, mig_dir: Path) -> dict:
    if not os.path.exists(db_path):
        raise SystemExit("database not found: %s" % db_path)
    conn = sqlite3.connect(db_path, isolation_level=None)
    try:
        before = conn.execute("PRAGMA user_version").fetchone()[0]
        todo = pending_migrations(mig_dir, before)
        report = {
            "user_version_before": before,
            "user_version_after": before,
            "reindexed_indexes": [],
            "duplicate_products_merged": 0,
            "order_items_repointed": 0,
            "order_items_quarantined": {r: 0 for r in REASONS},
            "row_counts": {},
        }
        if todo:
            backup = sqlite3.connect(db_path + ".bak")
            conn.backup(backup)
            backup.close()
            report["reindexed_indexes"] = repair_indexes(conn)
            conn.execute("BEGIN IMMEDIATE")
            try:
                for n, path in todo:
                    if n == 4:
                        merged, repointed, quarantined = fix_data(conn)
                        report["duplicate_products_merged"] = merged
                        report["order_items_repointed"] = repointed
                        report["order_items_quarantined"] = quarantined
                    for stmt in split_sql(path.read_text()):
                        conn.execute(stmt)
                fk = conn.execute("PRAGMA foreign_key_check").fetchall()
                if fk:
                    raise SystemExit("foreign_key_check failed: %s" % fk[:5])
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            if integrity(conn) != ["ok"]:
                raise SystemExit("integrity_check failed after migration")
        mode = conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
        if mode.lower() != "delete":
            raise SystemExit("could not switch journal_mode to DELETE (got %s)" % mode)
        report["user_version_after"] = conn.execute("PRAGMA user_version").fetchone()[0]
        report["row_counts"] = row_counts(conn)
    finally:
        conn.close()
    with open(report_path, "w") as fh:
        json.dump(report, fh, indent=2, sort_keys=True)
        fh.write("\n")
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("db")
    ap.add_argument("--report", required=True)
    ap.add_argument("--migrations", default=str(DEFAULT_MIGRATIONS))
    a = ap.parse_args(argv)
    migrate(a.db, a.report, Path(a.migrations))
    return 0


if __name__ == "__main__":
    sys.exit(main())
PYEOF
chmod +x tools/migrate.py
PY="$(command -v python3.12 || command -v python3)"
"$PY" tools/migrate.py data/inventory.db --report data/recovery_report.json
