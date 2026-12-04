#!/usr/bin/env python3
"""Inventory DB migration runner.

usage: migrate.py DB_PATH --report REPORT_JSON [--migrations DIR]

Applies every migrations/NNN_*.sql newer than PRAGMA user_version, in order.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

DEFAULT_MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


def prepare(db_path: str) -> None:
    """Clear lock debris left behind by the crashed picker host.

    The batch box refuses to open the file read-write while stale -wal/-shm
    files from the old host are lying around (SQLITE_BUSY), so drop them.
    """
    for suffix in ("-wal", "-shm"):
        try:
            os.remove(db_path + suffix)
        except FileNotFoundError:
            pass


def backup(db_path: str) -> str:
    dst = db_path + ".bak"
    shutil.copy2(db_path, dst)
    return dst


def pending_migrations(mig_dir: Path, current: int):
    out = []
    for p in sorted(mig_dir.glob("[0-9][0-9][0-9]_*.sql")):
        n = int(p.name[:3])
        if n > current:
            out.append((n, p))
    return out


def migrate(db_path: str, report_path: str, mig_dir: Path) -> dict:
    prepare(db_path)
    backup(db_path)
    conn = sqlite3.connect(db_path)
    before = conn.execute("PRAGMA user_version").fetchone()[0]
    for n, path in pending_migrations(mig_dir, before):
        print("applying %s" % path.name)
        conn.executescript(path.read_text())
    after = conn.execute("PRAGMA user_version").fetchone()[0]
    conn.close()
    report = {"user_version_before": before, "user_version_after": after}
    with open(report_path, "w") as fh:
        json.dump(report, fh, indent=2, sort_keys=True)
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
