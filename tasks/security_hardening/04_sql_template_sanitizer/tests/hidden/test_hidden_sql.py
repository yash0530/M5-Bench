"""Hidden AppSec verification suite for sqlsafebuild against real in-memory sqlite3."""

import sqlite3

import pytest

from sqlsafebuild import (
    InvalidIdentifierError,
    InvalidJSONPathError,
    InvalidOrderByError,
    SafeSelectBuilder,
    SQLSafetyError,
    TablePolicy,
    escape_like,
    execute_select,
    quote_identifier,
    validate_identifier,
    validate_json_path,
)


def _make_db() -> tuple[sqlite3.Connection, TablePolicy]:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE accounts (id INTEGER PRIMARY KEY, name TEXT, note TEXT, meta TEXT)")
    conn.execute("CREATE TABLE secrets (id INTEGER PRIMARY KEY, api_key TEXT)")
    conn.execute("INSERT INTO secrets VALUES (1, 'sk-top-secret-999')")
    conn.executemany(
        "INSERT INTO accounts (id, name, note, meta) VALUES (?, ?, ?, ?)",
        [
            (1, "alice", "100% legit", '{"tier":"pro","flags":["a"]}'),
            (2, "bob_dev", "plain note", '{"tier":"free","flags":["b"]}'),
            (3, "charlie\\x", "a_b literal", '{"tier":"pro","flags":["c"]}'),
            (4, "dana", "other", '{"tier":"free","flags":["d"]}'),
        ],
    )
    policy = TablePolicy(
        table="accounts",
        allowed_columns=frozenset({"id", "name", "note", "meta"}),
        allowed_json_paths={"meta": frozenset({"$.tier", "$.flags[0]"})},
    )
    return conn, policy


def test_comment_and_identifier_quote_escape_and_allowlist():
    conn, policy = _make_db()

    for bad in (
        'id" FROM secrets;--',
        "id -- comment",
        "id /* block */",
        "id; DROP TABLE accounts;--",
        "id\x00",
        "api_key",
        "1=1",
    ):
        with pytest.raises(InvalidIdentifierError):
            validate_identifier(bad, allowed=policy.allowed_columns)
        with pytest.raises(InvalidIdentifierError):
            SafeSelectBuilder(policy).select([bad])
        with pytest.raises(InvalidIdentifierError):
            SafeSelectBuilder(policy).where_eq(bad, 1)

    conn.execute('CREATE TABLE weird ("col""name" INTEGER)')
    conn.execute('INSERT INTO weird VALUES (42)')
    q_col = quote_identifier('col"name', allowed=['col"name'])
    assert q_col == '"col""name"'
    assert conn.execute(f"SELECT {q_col} FROM weird").fetchall() == [(42,)]

    with pytest.raises(InvalidIdentifierError):
        quote_identifier('bad"col')
    with pytest.raises(InvalidIdentifierError):
        quote_identifier("col--comment")


def test_json_path_injection_blocked_and_parameterized():
    conn, policy = _make_db()

    for bad_path in (
        "$.tier') = 'pro' OR 1=1 --",
        "$.tier' ) UNION SELECT 1, api_key, '', '' FROM secrets --",
        "$.unknown",
        "$.*",
        "$..tier",
        "tier",
        "$.tier /* x */",
    ):
        with pytest.raises(InvalidJSONPathError):
            validate_json_path(bad_path, allowed=policy.allowed_json_paths["meta"])
        with pytest.raises(InvalidJSONPathError):
            SafeSelectBuilder(policy).where_json_eq("meta", bad_path, "pro")

    q = (
        SafeSelectBuilder(policy)
        .select(["id", "name"])
        .where_json_eq("meta", "$.flags[0]", "c")
        .build()
    )
    assert "$.flags[0]" not in q.sql
    assert q.params == ("$.flags[0]", "c")
    assert execute_select(conn, q) == [{"id": 3, "name": "charlie\\x"}]


def test_like_wildcard_injection_blocked_against_sqlite():
    conn, policy = _make_db()

    assert escape_like("100%_a\\b") == "100\\%\\_a\\\\b"

    q_pct = SafeSelectBuilder(policy).select(["id"]).where_like("note", "%", mode="contains").build()
    assert execute_select(conn, q_pct) == [{"id": 1}]

    q_us = SafeSelectBuilder(policy).select(["id"]).where_like("note", "a_b", mode="contains").build()
    assert execute_select(conn, q_us) == [{"id": 3}]

    q_bs = SafeSelectBuilder(policy).select(["id"]).where_like("name", "charlie\\", mode="prefix").build()
    assert execute_select(conn, q_bs) == [{"id": 3}]

    q_ex = SafeSelectBuilder(policy).select(["id"]).where_like("name", "____", mode="exact").build()
    assert execute_select(conn, q_ex) == []


def test_order_by_expression_smuggling_blocked():
    conn, policy = _make_db()

    evil_orders = [
        ("(CASE WHEN (SELECT substr(api_key,1,1)='s' FROM secrets) THEN id ELSE -id END)", "ASC"),
        ("id, (SELECT 1/0)", "ASC"),
        ("name COLLATE NOCASE", "ASC"),
        ("id -- evil", "ASC"),
        ("1", "ASC"),
        ("id", "ASC; DROP TABLE accounts;--"),
        ("id", "ASC --"),
        ("id", "ASC NULLS FIRST"),
        ("api_key", "ASC"),
    ]
    for col, direction in evil_orders:
        with pytest.raises((InvalidOrderByError, SQLSafetyError)):
            SafeSelectBuilder(policy).order_by([(col, direction)])

    q = (
        SafeSelectBuilder(policy)
        .select(["id", "name"])
        .where_in("id", [1, 2, 3])
        .order_by([("name", "desc")])
        .limit(2, offset=1)
        .build()
    )
    rows = execute_select(conn, q)
    assert [r["id"] for r in rows] == [2, 1]
