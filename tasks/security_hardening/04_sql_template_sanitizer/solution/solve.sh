#!/usr/bin/env bash
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

cat > src/sqlsafebuild/builder.py <<'PYEOF'
"""Hardened parameterized SQLite3 query builder."""

from __future__ import annotations

import re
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


_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_JSON_PATH_RE = re.compile(r"^\$(\.[A-Za-z_][A-Za-z0-9_]{0,63}|\[[0-9]{1,6}\]){1,16}$")
_BAD_TOKENS = ("--", "/*", "*/", ";", "\x00", "\r", "\n")
_LIKE_MODES = frozenset({"contains", "prefix", "suffix", "exact"})


def _check_no_bad_tokens(val: str, err_cls: type[SQLSafetyError]) -> None:
    if any(tok in val for tok in _BAD_TOKENS):
        raise err_cls(f"disallowed SQL comment/control sequence in {val!r}")


def validate_identifier(name: str, *, allowed: Iterable[str] | None = None) -> str:
    """Validate SQL identifier against syntax rules and optional allowlist."""
    if not isinstance(name, str) or not name:
        raise InvalidIdentifierError("identifier must be a non-empty string")
    _check_no_bad_tokens(name, InvalidIdentifierError)
    if allowed is not None:
        allowed_set = set(allowed)
        if name not in allowed_set:
            raise InvalidIdentifierError(f"identifier {name!r} is not in allowlist")
        return name
    if not _IDENT_RE.fullmatch(name):
        raise InvalidIdentifierError(f"invalid identifier syntax: {name!r}")
    return name


def quote_identifier(name: str, *, allowed: Iterable[str] | None = None) -> str:
    """Validate and double-quote a SQLite identifier, escaping embedded quotes."""
    valid = validate_identifier(name, allowed=allowed)
    escaped = valid.replace('"', '""')
    return f'"{escaped}"'


def validate_json_path(path: str, *, allowed: Iterable[str] | None = None) -> str:
    """Validate SQLite JSONPath against strict grammar and optional allowlist."""
    if not isinstance(path, str) or not path:
        raise InvalidJSONPathError("JSON path must be a non-empty string")
    _check_no_bad_tokens(path, InvalidJSONPathError)
    if not _JSON_PATH_RE.fullmatch(path):
        raise InvalidJSONPathError(f"invalid JSON path syntax: {path!r}")
    if allowed is not None and path not in set(allowed):
        raise InvalidJSONPathError(f"JSON path {path!r} is not in allowlist")
    return path


def escape_like(term: str, *, escape_char: str = "\\") -> str:
    """Escape LIKE escape character and % / _ wildcards."""
    if not isinstance(term, str) or "\x00" in term:
        raise SQLSafetyError("LIKE term must be a string without NUL bytes")
    if not isinstance(escape_char, str) or len(escape_char) != 1 or escape_char in ("%", "_", "\x00"):
        raise SQLSafetyError("invalid LIKE escape character")
    return (
        term.replace(escape_char, escape_char * 2)
        .replace("%", escape_char + "%")
        .replace("_", escape_char + "_")
    )


class SafeSelectBuilder:
    """Hardened parameterized SQLite3 SELECT query builder."""

    def __init__(self, policy: TablePolicy):
        validate_identifier(policy.table)
        if not policy.allowed_columns:
            raise InvalidIdentifierError("allowed_columns must be non-empty")
        for col in policy.allowed_columns:
            validate_identifier(col)
        for jcol, jpaths in policy.allowed_json_paths.items():
            validate_identifier(jcol, allowed=policy.allowed_columns)
            for jp in jpaths:
                validate_json_path(jp)

        self.policy = policy
        self._cols: list[str] = [quote_identifier(c, allowed=policy.allowed_columns) for c in sorted(policy.allowed_columns)]
        self._where: list[str] = []
        self._params: list[Any] = []
        self._order: list[str] = []
        self._limit_sql: str = ""
        self._limit_params: list[Any] = []

    def select(self, columns: Iterable[str]) -> SafeSelectBuilder:
        cols = list(columns)
        if not cols:
            raise InvalidIdentifierError("select columns cannot be empty")
        self._cols = [quote_identifier(c, allowed=self.policy.allowed_columns) for c in cols]
        return self

    def where_eq(self, column: str, value: Any) -> SafeSelectBuilder:
        qcol = quote_identifier(column, allowed=self.policy.allowed_columns)
        if value is None:
            self._where.append(f"{qcol} IS NULL")
        else:
            self._where.append(f"{qcol} = ?")
            self._params.append(value)
        return self

    def where_in(self, column: str, values: Iterable[Any]) -> SafeSelectBuilder:
        qcol = quote_identifier(column, allowed=self.policy.allowed_columns)
        vals = list(values)
        if not vals:
            self._where.append("1 = 0")
            return self
        placeholders = ", ".join("?" for _ in vals)
        self._where.append(f"{qcol} IN ({placeholders})")
        self._params.extend(vals)
        return self

    def where_like(self, column: str, term: str, *, mode: str = "contains") -> SafeSelectBuilder:
        if mode not in _LIKE_MODES:
            raise SQLSafetyError(f"unsupported LIKE mode: {mode!r}")
        qcol = quote_identifier(column, allowed=self.policy.allowed_columns)
        escaped = escape_like(term, escape_char="\\")
        if mode == "contains":
            pat = f"%{escaped}%"
        elif mode == "prefix":
            pat = f"{escaped}%"
        elif mode == "suffix":
            pat = f"%{escaped}"
        else:
            pat = escaped
        self._where.append(f"{qcol} LIKE ? ESCAPE '\\'")
        self._params.append(pat)
        return self

    def where_json_eq(self, column: str, json_path: str, value: Any) -> SafeSelectBuilder:
        qcol = quote_identifier(column, allowed=self.policy.allowed_columns)
        if self.policy.allowed_json_paths:
            if column not in self.policy.allowed_json_paths:
                raise InvalidJSONPathError(f"column {column!r} has no allowlisted JSON paths")
            valid_path = validate_json_path(json_path, allowed=self.policy.allowed_json_paths[column])
        else:
            valid_path = validate_json_path(json_path)

        if value is None:
            self._where.append(f"json_extract({qcol}, ?) IS NULL")
            self._params.append(valid_path)
        else:
            self._where.append(f"json_extract({qcol}, ?) = ?")
            self._params.extend((valid_path, value))
        return self

    def order_by(self, specs: Iterable[tuple[str, str]]) -> SafeSelectBuilder:
        clauses: list[str] = []
        for item in specs:
            if not isinstance(item, tuple) or len(item) != 2:
                raise InvalidOrderByError("order_by specs must be (column, direction) pairs")
            col, direction = item
            try:
                qcol = quote_identifier(col, allowed=self.policy.allowed_columns)
            except InvalidIdentifierError as exc:
                raise InvalidOrderByError(f"disallowed ORDER BY column: {col!r}") from exc
            if not isinstance(direction, str) or direction.upper() not in ("ASC", "DESC"):
                raise InvalidOrderByError(f"invalid ORDER BY direction: {direction!r}")
            clauses.append(f"{qcol} {direction.upper()}")
        self._order.extend(clauses)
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
        table_sql = quote_identifier(self.policy.table)
        parts = [f"SELECT {', '.join(self._cols)} FROM {table_sql}"]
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
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for sqlsafebuild SQL injection vulnerabilities."""

import sqlite3

import pytest

from sqlsafebuild import (
    InvalidIdentifierError,
    InvalidJSONPathError,
    InvalidOrderByError,
    SafeSelectBuilder,
    TablePolicy,
    execute_select,
    quote_identifier,
)


def test_blocks_comment_quote_json_and_orderby_injection():
    policy = TablePolicy(
        table="users",
        allowed_columns=frozenset({"id", "name", "meta"}),
        allowed_json_paths={"meta": frozenset({"$.tier"})},
    )
    with pytest.raises(InvalidIdentifierError):
        quote_identifier('name" FROM secrets;--')
    with pytest.raises(InvalidJSONPathError):
        SafeSelectBuilder(policy).where_json_eq("meta", "$.tier') OR 1=1 --", "pro")
    with pytest.raises(InvalidOrderByError):
        SafeSelectBuilder(policy).order_by([("(CASE WHEN 1=1 THEN id ELSE name END)", "ASC")])


def test_like_wildcards_escaped_against_sqlite():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, meta TEXT)")
    conn.execute("INSERT INTO users VALUES (1, '100% legit', '{}')")
    conn.execute("INSERT INTO users VALUES (2, 'other', '{}')")
    policy = TablePolicy("users", frozenset({"id", "name", "meta"}))
    q = SafeSelectBuilder(policy).select(["id"]).where_like("name", "%", mode="contains").build()
    assert execute_select(conn, q) == [{"id": 1}]
PYEOF
