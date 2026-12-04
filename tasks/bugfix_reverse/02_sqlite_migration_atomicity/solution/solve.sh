#!/usr/bin/env bash
# Oracle: run each transactional migration *and* its ledger row inside one
# explicit transaction (executescript() auto-commits, so BEGIN must be part of
# the script), roll back on any failure, keep the no-transaction path, and add
# a reverse regression test.
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path

p = Path("src/migrakit/runner.py")
text = p.read_text()
old = '''def _apply(conn: sqlite3.Connection, migration: Migration, clock: Clock) -> None:
    try:
        conn.executescript(migration.sql)
    except sqlite3.Error as exc:
        raise MigrationError(migration, exc) from exc
    conn.execute(
        "INSERT INTO schema_migrations (version, name, checksum, applied_at) VALUES (?, ?, ?, ?)",
        (migration.version, migration.name, migration.checksum, clock()),
    )
    conn.commit()
'''
new = '''_RECORD = "INSERT INTO schema_migrations (version, name, checksum, applied_at) VALUES (?, ?, ?, ?)"


def _apply(conn: sqlite3.Connection, migration: Migration, clock: Clock) -> None:
    record = (migration.version, migration.name, migration.checksum, clock())
    if not migration.transactional:
        try:
            conn.executescript(migration.sql)
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.rollback()
            raise MigrationError(migration, exc) from exc
        conn.execute(_RECORD, record)
        conn.commit()
        return
    # executescript() first COMMITs any pending transaction and then runs the
    # script in autocommit mode, so a plain executescript(sql) is NOT atomic.
    # Open the transaction inside the script itself and finish it (ledger row
    # included) on the same connection.
    try:
        conn.executescript("BEGIN;\\n" + migration.sql + "\\n")
        conn.execute(_RECORD, record)
        conn.commit()
    except BaseException as exc:
        if conn.in_transaction:
            conn.rollback()
        if isinstance(exc, sqlite3.Error):
            raise MigrationError(migration, exc) from exc
        raise
'''
assert text.count(old) == 1
p.write_text(text.replace(old, new))
PYEOF

cat > tests/test_atomicity.py <<'PYEOF'
"""Regression: a failing migration must not leave partial schema/data behind."""
import sqlite3

import pytest

from conftest import tables
from migrakit import MigrationError, applied, migrate

BAD = (
    "CREATE TABLE audit_log (id INTEGER PRIMARY KEY, msg TEXT);\n"
    "INSERT INTO audit_log (msg) VALUES ('first; row');\n"
    "CREATE INDEX audit_bad ON audit_log (no_such_column);\n"
)


@pytest.mark.parametrize("isolation", ["", None])
def test_failed_migration_is_rolled_back_and_can_be_rerun(make_migrations, tmp_path, isolation):
    d = make_migrations({"0001_a.sql": "CREATE TABLE a (x);", "0002_audit.sql": BAD})
    conn = sqlite3.connect(tmp_path / "db.sqlite3", isolation_level=isolation)
    with pytest.raises(MigrationError):
        migrate(conn, d)
    assert not conn.in_transaction
    assert tables(conn) == {"a", "schema_migrations"}
    assert sorted(applied(conn)) == [1]

    (d / "0002_audit.sql").write_text(BAD.replace("no_such_column", "msg"))
    assert migrate(conn, d) == [2]
    assert conn.execute("SELECT msg FROM audit_log").fetchall() == [("first; row",)]
PYEOF
