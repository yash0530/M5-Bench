"""Hidden ground truth for migrakit atomicity (never shipped to the agent)."""
import sqlite3
from pathlib import Path

import pytest

from migrakit import ChecksumMismatch, MigrationError, applied, migrate, status


def write(d: Path, files: dict) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    for name, sql in files.items():
        (d / name).write_text(sql)
    return d


def tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index', 'trigger')")}


GOOD_1 = "CREATE TABLE accounts (id INTEGER PRIMARY KEY, email TEXT NOT NULL);\n"
BAD_2 = (
    "CREATE TABLE audit_log (id INTEGER PRIMARY KEY, msg TEXT);\n"
    "CREATE INDEX audit_log_msg ON audit_log (msg);\n"
    "INSERT INTO accounts (id, email) VALUES (1, 'seed@example.com');\n"
    "ALTER TABLE accounts ADD COLUMN nickname TEXT;\n"
    "INSERT INTO audit_log (msg) VALUES ('created; ok');\n"
    "CREATE INDEX accounts_nick ON accounts (nick_name);\n"  # typo -> fails here
)
FIXED_2 = BAD_2.replace("nick_name", "nickname")


@pytest.mark.parametrize("isolation", ["", "DEFERRED", "IMMEDIATE", None])
def test_failed_migration_leaves_no_trace_and_rerun_succeeds(tmp_path, isolation):
    d = write(tmp_path / "m", {"0001_accounts.sql": GOOD_1, "0002_audit.sql": BAD_2})
    conn = sqlite3.connect(tmp_path / "db.sqlite3", isolation_level=isolation)
    with pytest.raises(MigrationError) as exc:
        migrate(conn, d)
    assert exc.value.version == 2
    assert not conn.in_transaction, "connection left inside a dangling transaction"
    assert sorted(applied(conn)) == [1]
    assert tables(conn) == {"accounts", "schema_migrations"}
    assert [r[1] for r in conn.execute("PRAGMA table_info(accounts)")] == ["id", "email"]
    assert conn.execute("SELECT count(*) FROM accounts").fetchone() == (0,)

    # Another connection can write immediately (no lock held by a stray txn).
    other = sqlite3.connect(tmp_path / "db.sqlite3", timeout=0.1)
    other.execute("INSERT INTO accounts (email) VALUES ('x@example.com')")
    other.commit()
    other.execute("DELETE FROM accounts")
    other.commit()
    other.close()

    write(d, {"0002_audit.sql": FIXED_2})
    assert migrate(conn, d) == [2]
    assert {"audit_log", "audit_log_msg", "accounts_nick"} <= tables(conn)
    assert conn.execute("SELECT msg FROM audit_log").fetchall() == [("created; ok",)]
    assert migrate(conn, d) == []
    assert status(conn, d) == [(1, "accounts", "applied"), (2, "audit", "applied")]


def test_path_target_failure_is_atomic(tmp_path):
    d = write(tmp_path / "m", {"0001_accounts.sql": GOOD_1, "0002_audit.sql": BAD_2})
    db = tmp_path / "db.sqlite3"
    with pytest.raises(MigrationError):
        migrate(db, d)
    conn = sqlite3.connect(db)
    assert tables(conn) == {"accounts", "schema_migrations"}
    write(d, {"0002_audit.sql": FIXED_2})
    assert migrate(db, d) == [2]


def test_data_only_failure_rolls_back_rows(tmp_path):
    d = write(tmp_path / "m", {
        "0001_t.sql": "CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT NOT NULL);",
        "0002_seed.sql": "INSERT INTO t (v) VALUES ('a');\nINSERT INTO t (v) VALUES ('b');\nINSERT INTO t (v) VALUES (NULL);",
    })
    conn = sqlite3.connect(":memory:")
    with pytest.raises(MigrationError):
        migrate(conn, d)
    assert conn.execute("SELECT count(*) FROM t").fetchone() == (0,)
    assert sorted(applied(conn)) == [1]


def test_trigger_bodies_and_semicolons_in_literals(tmp_path):
    d = write(tmp_path / "m", {
        "0001_t.sql": (
            "CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT);\n"
            "CREATE TABLE log (msg TEXT);\n"
            "CREATE TRIGGER t_ins AFTER INSERT ON t BEGIN\n"
            "  INSERT INTO log (msg) VALUES ('ins; ' || new.v);\n"
            "  INSERT INTO log (msg) VALUES ('second; stmt');\n"
            "END;\n"
            "INSERT INTO t (v) VALUES ('semi;colon');\n"
            "-- trailing comment without newline"
        ),
    })
    conn = sqlite3.connect(":memory:")
    assert migrate(conn, d) == [1]
    assert conn.execute("SELECT msg FROM log ORDER BY rowid").fetchall() == [("ins; semi;colon",), ("second; stmt",)]


def test_failure_inside_trigger_migration_rolls_back_everything(tmp_path):
    d = write(tmp_path / "m", {
        "0001_t.sql": (
            "CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT);\n"
            "CREATE TRIGGER t_ins AFTER INSERT ON t BEGIN INSERT INTO missing_table VALUES (1); END;\n"
            "INSERT INTO t (v) VALUES ('boom');\n"
        ),
    })
    conn = sqlite3.connect(":memory:")
    with pytest.raises(MigrationError):
        migrate(conn, d)
    assert tables(conn) == {"schema_migrations"}
    assert not conn.in_transaction


def test_no_transaction_migrations_still_work(tmp_path):
    d = write(tmp_path / "m", {
        "0001_t.sql": "CREATE TABLE t (x);",
        "0002_vacuum.sql": "\n-- migrakit:no-transaction\nVACUUM;\n",
        "0003_u.sql": "CREATE TABLE u (x);",
    })
    for isolation in ("", None):
        db = tmp_path / f"db{isolation is None}.sqlite3"
        conn = sqlite3.connect(db, isolation_level=isolation)
        assert migrate(conn, d) == [1, 2, 3]
        assert sorted(applied(conn)) == [1, 2, 3]
        assert not conn.in_transaction


def test_no_transaction_failure_is_reported_and_not_recorded(tmp_path):
    d = write(tmp_path / "m", {"0001_bad.sql": "-- migrakit:no-transaction\nVACUUM nonsense garbage;"})
    conn = sqlite3.connect(":memory:")
    with pytest.raises(MigrationError):
        migrate(conn, d)
    assert applied(conn) == {}
    assert not conn.in_transaction


def test_earlier_migrations_in_same_run_stay_committed(tmp_path):
    d = write(tmp_path / "m", {
        "1_a.sql": "CREATE TABLE a (x);",
        "2_b.sql": "CREATE TABLE b (x);",
        "10_c.sql": "CREATE TABLE c (x);\nCREATE TABLE c (x);",
    })
    db = tmp_path / "db.sqlite3"
    with pytest.raises(MigrationError) as exc:
        migrate(db, d)
    assert exc.value.version == 10
    fresh = sqlite3.connect(db)
    assert sorted(applied(fresh)) == [1, 2]
    assert tables(fresh) == {"a", "b", "schema_migrations"}


def test_checksum_and_ledger_untouched_by_failure(tmp_path):
    d = write(tmp_path / "m", {"0001_a.sql": "CREATE TABLE a (x);"})
    conn = sqlite3.connect(":memory:")
    migrate(conn, d, clock=lambda: "T0")
    write(d, {"0002_b.sql": "CREATE TABLE b (x);\nSELECT * FROM nope;"})
    with pytest.raises(MigrationError):
        migrate(conn, d, clock=lambda: "T1")
    assert [(a.version, a.applied_at) for a in applied(conn).values()] == [(1, "T0")]
    (d / "0001_a.sql").write_text("CREATE TABLE a (x, y);")
    with pytest.raises(ChecksumMismatch):
        migrate(conn, d)


def test_project_migrations(tmp_path):
    project = Path(__file__).resolve().parent.parent / "db" / "migrations"
    db = tmp_path / "p.sqlite3"
    assert migrate(db, project) == [1, 2, 3, 4, 5]
    assert migrate(db, project) == []
