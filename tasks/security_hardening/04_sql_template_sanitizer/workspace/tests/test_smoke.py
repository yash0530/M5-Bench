"""Public smoke tests for sqlsafebuild (basic parameterized SELECT against sqlite3)."""

import sqlite3

from sqlsafebuild import SafeSelectBuilder, TablePolicy, execute_select


def test_basic_select_with_sqlite():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, meta TEXT)")
    conn.execute("INSERT INTO users (id, name, meta) VALUES (1, 'alice', '{\"tier\":\"pro\"}')")
    conn.execute("INSERT INTO users (id, name, meta) VALUES (2, 'bob', '{\"tier\":\"free\"}')")

    policy = TablePolicy(
        table="users",
        allowed_columns=frozenset({"id", "name", "meta"}),
        allowed_json_paths={"meta": frozenset({"$.tier"})},
    )
    q = (
        SafeSelectBuilder(policy)
        .select(["id", "name"])
        .where_json_eq("meta", "$.tier", "pro")
        .order_by([("id", "ASC")])
        .limit(10)
        .build()
    )
    rows = execute_select(conn, q)
    assert rows == [{"id": 1, "name": "alice"}]
