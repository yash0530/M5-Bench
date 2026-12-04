import sqlite3
from pathlib import Path

import pytest

PROJECT_MIGRATIONS = Path(__file__).resolve().parent.parent / "db" / "migrations"


@pytest.fixture
def project_migrations() -> Path:
    return PROJECT_MIGRATIONS


@pytest.fixture
def make_migrations(tmp_path):
    """Write ``{filename: sql}`` into a fresh migrations directory and return it."""

    def _make(files: dict[str, str], directory: Path | None = None) -> Path:
        d = directory or (tmp_path / "migrations")
        d.mkdir(parents=True, exist_ok=True)
        for name, sql in files.items():
            (d / name).write_text(sql)
        return d

    return _make


@pytest.fixture
def db_path(tmp_path) -> Path:
    return tmp_path / "app.sqlite3"


def tables(db) -> set[str]:
    conn = db if isinstance(db, sqlite3.Connection) else sqlite3.connect(db)
    try:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        if conn is not db:
            conn.close()
