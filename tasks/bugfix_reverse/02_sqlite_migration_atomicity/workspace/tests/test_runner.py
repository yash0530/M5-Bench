import sqlite3

import pytest

from conftest import tables
from migrakit import ChecksumMismatch, MigrationError, applied, migrate, status


def fixed_clock():
    return "2026-01-01T00:00:00Z"


def test_project_migrations_apply_cleanly(db_path, project_migrations):
    assert migrate(db_path, project_migrations, clock=fixed_clock) == [1, 2, 3, 4, 5]
    assert {"accounts", "invoices", "invoice_audit", "schema_migrations"} <= tables(db_path)
    assert migrate(db_path, project_migrations) == []


def test_trigger_from_migration_works(db_path, project_migrations):
    migrate(db_path, project_migrations)
    conn = sqlite3.connect(db_path)
    conn.execute("INSERT INTO accounts (id, email) VALUES (1, 'a@example.com')")
    conn.execute("INSERT INTO invoices (id, account_id, amount_cents) VALUES (1, 1, 500)")
    conn.execute("UPDATE invoices SET status = 'paid' WHERE id = 1")
    conn.commit()
    assert conn.execute("SELECT change FROM invoice_audit").fetchall() == [("open -> paid; by trigger",)]


def test_ledger_rows(db_path, make_migrations):
    d = make_migrations({"0001_a.sql": "CREATE TABLE a (x);", "0002_b.sql": "CREATE TABLE b (x);"})
    migrate(db_path, d, clock=fixed_clock)
    conn = sqlite3.connect(db_path)
    rows = applied(conn)
    assert sorted(rows) == [1, 2]
    assert rows[2].name == "b" and rows[2].applied_at == "2026-01-01T00:00:00Z"


def test_resumes_where_it_left_off(db_path, make_migrations):
    d = make_migrations({"0001_a.sql": "CREATE TABLE a (x);"})
    assert migrate(db_path, d) == [1]
    make_migrations({"0002_b.sql": "CREATE TABLE b (x);"}, d)
    assert migrate(db_path, d) == [2]


def test_accepts_connection_objects(make_migrations):
    conn = sqlite3.connect(":memory:")
    d = make_migrations({"0001_a.sql": "CREATE TABLE a (x);"})
    assert migrate(conn, d) == [1]
    assert "a" in tables(conn)


def test_failing_migration_raises_and_is_not_recorded(db_path, make_migrations):
    d = make_migrations({"0001_a.sql": "CREATE TABLE a (x);", "0002_bad.sql": "CREATE TABLE oops (;"})
    with pytest.raises(MigrationError) as exc:
        migrate(db_path, d)
    assert exc.value.version == 2
    assert sorted(applied(sqlite3.connect(db_path))) == [1]


def test_checksum_mismatch(db_path, make_migrations):
    d = make_migrations({"0001_a.sql": "CREATE TABLE a (x);"})
    migrate(db_path, d)
    (d / "0001_a.sql").write_text("CREATE TABLE a (x, y);")
    assert status(db_path, d) == [(1, "a", "modified")]
    with pytest.raises(ChecksumMismatch):
        migrate(db_path, d)


def test_status(db_path, make_migrations):
    d = make_migrations({"0001_a.sql": "CREATE TABLE a (x);"})
    migrate(db_path, d)
    make_migrations({"0002_b.sql": "CREATE TABLE b (x);"}, d)
    assert status(db_path, d) == [(1, "a", "applied"), (2, "b", "pending")]
