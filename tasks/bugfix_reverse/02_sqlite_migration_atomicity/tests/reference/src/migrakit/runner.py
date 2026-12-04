"""Apply migrations to a SQLite database and track them in ``schema_migrations``."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator

from .discovery import Migration, discover

LEDGER_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    checksum   TEXT NOT NULL,
    applied_at TEXT NOT NULL
)
"""

Target = str | Path | sqlite3.Connection
Clock = Callable[[], str]


class MigrationError(RuntimeError):
    """A migration failed to apply. Nothing from that migration is persisted."""

    def __init__(self, migration: Migration, cause: BaseException) -> None:
        super().__init__(f"migration {migration.version} ({migration.name}) failed: {cause}")
        self.version = migration.version
        self.name = migration.name


class ChecksumMismatch(RuntimeError):
    """An already-applied migration file was edited after the fact."""

    def __init__(self, version: int, name: str) -> None:
        super().__init__(f"applied migration {version} ({name}) was modified on disk")
        self.version = version


@dataclass(frozen=True)
class AppliedMigration:
    version: int
    name: str
    checksum: str
    applied_at: str


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def _connection(target: Target) -> Iterator[sqlite3.Connection]:
    if isinstance(target, sqlite3.Connection):
        yield target
        return
    conn = sqlite3.connect(str(target))
    try:
        yield conn
    finally:
        conn.close()


def _ensure_ledger(conn: sqlite3.Connection) -> None:
    conn.execute(LEDGER_DDL)
    conn.commit()


def applied(conn: sqlite3.Connection) -> dict[int, AppliedMigration]:
    _ensure_ledger(conn)
    rows = conn.execute("SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version")
    return {r[0]: AppliedMigration(*r) for r in rows}


_RECORD = "INSERT INTO schema_migrations (version, name, checksum, applied_at) VALUES (?, ?, ?, ?)"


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
        conn.executescript("BEGIN;\n" + migration.sql + "\n")
        conn.execute(_RECORD, record)
        conn.commit()
    except BaseException as exc:
        if conn.in_transaction:
            conn.rollback()
        if isinstance(exc, sqlite3.Error):
            raise MigrationError(migration, exc) from exc
        raise


def migrate(target: Target, directory: str | Path, *, clock: Clock = utcnow) -> list[int]:
    """Apply every pending migration in version order.

    Returns the versions applied by this call (``[]`` when already up to date).
    Each migration is committed on its own, so when migration N fails the
    migrations before it stay applied and a later run resumes at N.
    """
    migrations = discover(directory)
    with _connection(target) as conn:
        done = applied(conn)
        newly: list[int] = []
        for m in migrations:
            prior = done.get(m.version)
            if prior is not None:
                if prior.checksum != m.checksum:
                    raise ChecksumMismatch(m.version, m.name)
                continue
            _apply(conn, m, clock)
            newly.append(m.version)
        return newly


def status(target: Target, directory: str | Path) -> list[tuple[int, str, str]]:
    """``(version, name, state)`` for every migration on disk; state is applied|pending|modified."""
    migrations = discover(directory)
    with _connection(target) as conn:
        done = applied(conn)
    out = []
    for m in migrations:
        prior = done.get(m.version)
        if prior is None:
            state = "pending"
        elif prior.checksum != m.checksum:
            state = "modified"
        else:
            state = "applied"
        out.append((m.version, m.name, state))
    return out
