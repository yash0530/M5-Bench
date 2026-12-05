"""Parameterized SQLite3 query builder (vulnerable initial version)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any


class SQLSafetyError(ValueError):
    """Base error for unsafe SQL identifiers, paths, or clauses."""


class InvalidIdentifierError(SQLSafetyError):
    """Raised on invalid or unallowlisted SQL identifiers."""


class InvalidJSONPathError(SQLSafetyError):
    """Raised on invalid or unallowlisted JSON paths."""


class InvalidOrderByError(SQLSafetyError):
    """Raised on invalid ORDER BY column or direction."""


@dataclass(frozen=True)
class TablePolicy:
    table: str
    allowed_columns: frozenset[str]
    allowed_json_paths: Mapping[str, frozenset[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class BuiltQuery:
    sql: str
    params: tuple[Any, ...]


def validate_identifier(name: str, *, allowed: Iterable[str] | None = None) -> str:
    """Validate SQL identifier (buggy: does not check comments, quotes, or allowlists)."""
    if not isinstance(name, str) or not name:
        raise InvalidIdentifierError("empty identifier")
    return name


def quote_identifier(name: str, *, allowed: Iterable[str] | None = None) -> str:
    """Quote SQLite identifier (buggy: wraps raw string without escaping quotes or checking rules)."""
    valid = validate_identifier(name, allowed=allowed)
    return f'"{valid}"'


def validate_json_path(path: str, *, allowed: Iterable[str] | None = None) -> str:
    """Validate JSON path (buggy: accepts arbitrary strings)."""
    if not isinstance(path, str) or not path:
        raise InvalidJSONPathError("empty JSON path")
    return path


def escape_like(term: str, *, escape_char: str = "\\") -> str:
    """Escape LIKE wildcards (buggy: returns term unescaped)."""
    if not isinstance(term, str):
        raise SQLSafetyError("term must be a string")
    return term


class SafeSelectBuilder:
    """SQLite3 SELECT query builder (vulnerable initial version)."""

    def __init__(self, policy: TablePolicy):
        self.policy = policy
        self._cols: list[str] = sorted(policy.allowed_columns)
        self._where: list[str] = []
        self._params: list[Any] = []
        self._order: list[str] = []
        self._limit_sql: str = ""
        self._limit_params: list[Any] = []

    def select(self, columns: Iterable[str]) -> SafeSelectBuilder:
        cols = list(columns)
        if not cols:
            raise InvalidIdentifierError("select columns cannot be empty")
        self._cols = [quote_identifier(c) for c in cols]
        return self

    def where_eq(self, column: str, value: Any) -> SafeSelectBuilder:
        qcol = quote_identifier(column)
        if value is None:
            self._where.append(f"{qcol} IS NULL")
        else:
            self._where.append(f"{qcol} = ?")
            self._params.append(value)
        return self

    def where_in(self, column: str, values: Iterable[Any]) -> SafeSelectBuilder:
        qcol = quote_identifier(column)
        vals = list(values)
        if not vals:
            self._where.append("1 = 0")
            return self
        placeholders = ", ".join("?" for _ in vals)
        self._where.append(f"{qcol} IN ({placeholders})")
        self._params.extend(vals)
        return self

    def where_like(self, column: str, term: str, *, mode: str = "contains") -> SafeSelectBuilder:
        qcol = quote_identifier(column)
        escaped = escape_like(term)
        if mode == "contains":
            pat = f"%{escaped}%"
        elif mode == "prefix":
            pat = f"{escaped}%"
        elif mode == "suffix":
            pat = f"%{escaped}"
        elif mode == "exact":
            pat = escaped
        else:
            raise SQLSafetyError(f"unsupported LIKE mode: {mode!r}")
        # BUG: no ESCAPE clause and escape_like did not escape %, _, or \.
        self._where.append(f"{qcol} LIKE ?")
        self._params.append(pat)
        return self

    def where_json_eq(self, column: str, json_path: str, value: Any) -> SafeSelectBuilder:
        qcol = quote_identifier(column)
        # BUG: interpolates json_path directly into SQL string!
        if value is None:
            self._where.append(f"json_extract({qcol}, '{json_path}') IS NULL")
        else:
            self._where.append(f"json_extract({qcol}, '{json_path}') = ?")
            self._params.append(value)
        return self

    def order_by(self, specs: Iterable[tuple[str, str]]) -> SafeSelectBuilder:
        # BUG: interpolates unvalidated column expressions and direction strings!
        for col, direction in specs:
            self._order.append(f"{col} {direction}")
        return self

    def limit(self, n: int, offset: int = 0) -> SafeSelectBuilder:
        if isinstance(n, bool) or not isinstance(n, int) or n < 0:
            raise SQLSafetyError("limit must be non-negative int")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise SQLSafetyError("offset must be non-negative int")
        self._limit_sql = "LIMIT ? OFFSET ?"
        self._limit_params = [n, offset]
        return self

    def build(self) -> BuiltQuery:
        cols_sql = ", ".join(
            quote_identifier(c) if not c.startswith('"') else c for c in self._cols
        )
        parts = [f"SELECT {cols_sql} FROM {quote_identifier(self.policy.table)}"]
        if self._where:
            parts.append("WHERE " + " AND ".join(self._where))
        if self._order:
            parts.append("ORDER BY " + ", ".join(self._order))
        if self._limit_sql:
            parts.append(self._limit_sql)
        return BuiltQuery(" ".join(parts), tuple(self._params + self._limit_params))


def execute_select(conn: sqlite3.Connection, query: BuiltQuery) -> list[dict[str, Any]]:
    """Execute a BuiltQuery against sqlite3 and return rows as dicts."""
    cur = conn.execute(query.sql, query.params)
    cols = [d[0] for d in (cur.description or [])]
    return [dict(zip(cols, row)) for row in cur.fetchall()]
