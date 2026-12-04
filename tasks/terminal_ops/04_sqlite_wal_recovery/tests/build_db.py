#!/usr/bin/env python3
"""Build a v3 inventory DB whose newest committed transactions live only in the WAL.

Usage: build_db.py DB_PATH MIGRATIONS_DIR SEED

Result:
  DB_PATH        main file (WAL mode, user_version=3, stale idx_audit_created)
  DB_PATH-wal    committed-but-uncheckpointed transactions (writer was killed)
"""
from __future__ import annotations

import os
import random
import sqlite3
import subprocess
import sys

CUSTOMERS = ["acme", "globex", "initech", "umbrella", "hooli", "stark", "wayne", "tyrell", "soylent", "wonka"]
WORDS = ["bolt", "nut", "washer", "bracket", "hinge", "spring", "gear", "pulley", "clamp", "rivet", "shim", "valve"]


def apply_base_migrations(conn: sqlite3.Connection, mig_dir: str) -> None:
    for name in ("001_init.sql", "002_audit_log.sql", "003_lookup_indexes.sql"):
        with open(os.path.join(mig_dir, name)) as fh:
            conn.executescript(fh.read())


def sku_variant(rng: random.Random, sku: str) -> str:
    choice = rng.randint(0, 3)
    if choice == 0:
        return sku.lower()
    if choice == 1:
        return sku + " "
    if choice == 2:
        return " " + sku.capitalize()
    return sku[:3].lower() + sku[3:] + "  "


def build(db_path: str, mig_dir: str, seed: int) -> None:
    rng = random.Random(seed)
    for suffix in ("", "-wal", "-shm", "-journal"):
        if os.path.exists(db_path + suffix):
            os.remove(db_path + suffix)
    conn = sqlite3.connect(db_path)
    apply_base_migrations(conn, mig_dir)

    # ---- products: canonical-looking SKUs, lowercase stragglers, duplicate groups
    products = []
    pid = 0
    base_skus = ["%s-%d" % (rng.choice(["AB", "CD", "EF", "GH", "KX"]), 1000 + i * 7) for i in range(64)]
    for sku in base_skus:
        pid += 1
        stored = sku.lower() if rng.random() < 0.08 else sku
        products.append((pid, stored, "%s %s" % (rng.choice(WORDS), sku[-4:]), rng.randint(0, 400)))
    dup_sources = rng.sample(base_skus, 8)
    for sku in dup_sources:
        for _ in range(rng.randint(1, 2)):
            pid += 1
            products.append((pid, sku_variant(rng, sku), "%s (import)" % sku, rng.randint(0, 50)))
    # one group where the *lowest* id is the ugly variant: survivor must still be lowest id
    ugly = rng.choice([s for s in base_skus if s not in dup_sources])
    products = [(p[0] + 1, p[1], p[2], p[3]) for p in products]
    products.insert(0, (1, " " + ugly.lower(), "%s (legacy)" % ugly, rng.randint(0, 30)))
    pid = len(products)
    for p in products:
        conn.execute(
            "INSERT INTO products (id, sku, name, qty_on_hand, created_at) VALUES (?,?,?,?,?)",
            (p[0], p[1], p[2], p[3], "2025-%02d-%02dT09:00:00Z" % (rng.randint(1, 12), rng.randint(1, 28))),
        )
    product_ids = [p[0] for p in products]

    # ---- orders (with a few ids deleted later to leave holes)
    order_ids = list(range(1, 161))
    for oid in order_ids:
        conn.execute(
            "INSERT INTO orders (id, customer, placed_at, status) VALUES (?,?,?,?)",
            (oid, rng.choice(CUSTOMERS), "2026-%02d-%02dT%02d:00:00Z" % (rng.randint(1, 11), rng.randint(1, 28), rng.randint(0, 23)),
             rng.choice(["open", "open", "picked", "shipped", "shipped", "cancelled"])),
        )
    item_id = 0
    for oid in order_ids:
        for _ in range(rng.randint(1, 4)):
            item_id += 1
            conn.execute(
                "INSERT INTO order_items (id, order_id, product_id, qty, unit_price_cents) VALUES (?,?,?,?,?)",
                (item_id, oid, rng.choice(product_ids), rng.randint(1, 12), rng.randint(99, 25000)),
            )
    # defects already present in the main file
    for bad_pid in (rng.randint(3000, 3999), rng.randint(4000, 4999)):
        item_id += 1
        conn.execute("INSERT INTO order_items VALUES (?,?,?,?,?)", (item_id, rng.choice(order_ids), bad_pid, 2, 500))
    for _ in range(2):
        item_id += 1
        conn.execute("INSERT INTO order_items VALUES (?,?,?,?,?)", (item_id, rng.choice(order_ids), rng.choice(product_ids), 0, 750))
    gone_orders = rng.sample(order_ids[10:], 2)
    conn.execute("DELETE FROM orders WHERE id IN (?,?)", gone_orders)

    # ---- audit log + a stale index (entries no longer match their rows)
    for i in range(1, 321):
        conn.execute(
            "INSERT INTO audit_log (id, created_at, actor, action, detail) VALUES (?,?,?,?,?)",
            (i, "2026-%02d-%02dT%02d:%02d:00Z" % (rng.randint(1, 11), rng.randint(1, 28), rng.randint(0, 23), rng.randint(0, 59)),
             rng.choice(["svc-picker", "svc-sync", "admin"]), rng.choice(["adjust", "pick", "receive", "count"]), None),
        )
    conn.commit()
    conn.execute("PRAGMA user_version = 3")
    conn.commit()
    conn.execute("PRAGMA writable_schema = ON")
    conn.execute("UPDATE sqlite_master SET sql = 'CREATE INDEX idx_audit_created ON audit_log(actor)' WHERE name = 'idx_audit_created'")
    conn.commit()
    conn.close()
    conn = sqlite3.connect(db_path)
    stale = rng.sample(range(1, 321), 11)
    conn.executemany("UPDATE audit_log SET created_at = '2026-11-30T23:59:00Z' WHERE id = ?", [(s,) for s in stale])
    conn.commit()
    conn.execute("PRAGMA writable_schema = ON")
    conn.execute("UPDATE sqlite_master SET sql = 'CREATE INDEX idx_audit_created ON audit_log(created_at)' WHERE name = 'idx_audit_created'")
    conn.commit()
    conn.close()

    # ---- last hour of activity: committed in WAL, writer killed before checkpoint
    wal_dup = rng.choice(dup_sources)
    victim_product = rng.choice([p for p in product_ids[5:40]])
    victim_order = rng.choice(order_ids[20:120])
    script = r'''
import sqlite3, os, random, sys
rng = random.Random(%(seed)d * 7919)
c = sqlite3.connect(%(db)r, isolation_level=None)
c.execute("PRAGMA journal_mode=WAL")
c.execute("PRAGMA wal_autocheckpoint=0")
pids = [r[0] for r in c.execute("SELECT id FROM products")]
item = c.execute("SELECT max(id) FROM order_items").fetchone()[0]
# T1: rush of new orders
c.execute("BEGIN")
for oid in range(9001, 9029):
    c.execute("INSERT INTO orders VALUES (?,?,?,?)", (oid, rng.choice(%(cust)r), "2026-12-01T%%02d:%%02d:00Z" %% (rng.randint(8, 9), rng.randint(0, 59)), "open"))
    for _ in range(rng.randint(1, 3)):
        item += 1
        c.execute("INSERT INTO order_items VALUES (?,?,?,?,?)", (item, oid, rng.choice(pids), rng.randint(1, 6), rng.randint(99, 9000)))
c.execute("COMMIT")
# T2: cycle count adjustments
c.execute("BEGIN")
for p in rng.sample(pids, 12):
    c.execute("UPDATE products SET qty_on_hand = qty_on_hand + ? WHERE id = ?", (rng.randint(1, 40), p))
c.execute("COMMIT")
# T3: supplier import re-creates an existing SKU with sloppy casing
c.execute("BEGIN")
c.execute("INSERT INTO products (id, sku, name, qty_on_hand, created_at) VALUES (?,?,?,?,?)", (%(newpid)d, %(waldup)r, "re-import", 17, "2026-12-01T09:12:00Z"))
for oid in (9003, 9011, 9020):
    item += 1
    c.execute("INSERT INTO order_items VALUES (?,?,?,?,?)", (item, oid, %(newpid)d, 2, 1299))
c.execute("COMMIT")
# T4: product discontinued (hard delete, leaves dangling order_items)
c.execute("DELETE FROM products WHERE id = ?", (%(victim_product)d,))
# T5: order purged by GDPR job (items left behind)
c.execute("DELETE FROM orders WHERE id = ?", (%(victim_order)d,))
# T6: a scanner glitch
item += 1
c.execute("INSERT INTO order_items VALUES (?,?,?,?,?)", (item, 9005, pids[3], -1, 450))
os._exit(0)
''' % {
        "seed": seed,
        "db": db_path,
        "cust": CUSTOMERS,
        "newpid": pid + 100,
        "waldup": "  " + wal_dup.lower(),
        "victim_product": victim_product,
        "victim_order": victim_order,
    }
    subprocess.run([sys.executable, "-c", script], check=True)
    if os.path.exists(db_path + "-shm"):
        os.remove(db_path + "-shm")
    if not os.path.exists(db_path + "-wal") or os.path.getsize(db_path + "-wal") == 0:
        raise SystemExit("expected a non-empty WAL")


if __name__ == "__main__":
    build(sys.argv[1], sys.argv[2], int(sys.argv[3]))
