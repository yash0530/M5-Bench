#!/usr/bin/env bash
# Oracle fix for QuerySmith #319:
# 1. pushdown.py: enforce is_null_rejecting before converting LEFT -> INNER and keep L-only ON predicates in LEFT joins
# 2. reorder.py: only flatten contiguous JoinType.INNER subtrees (respect LEFT/SEMI/ANTI barriers)
# 3. executor.py: skip None keys in HashJoin build and probe phases per SQL 3VL
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path


def sub(path: str, old: str, new: str) -> None:
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    assert text.count(old) == 1, (path, old)
    p.write_text(text.replace(old, new), encoding="utf-8")


sub(
    "src/querysmith/pushdown.py",
    '''            elif kind is JoinType.LEFT and refs <= rcols:
                # BUG: Converts LEFT -> INNER and pushes right-only predicate into R
                # without checking whether ``c`` is strictly null-rejecting on rcols!
                kind = JoinType.INNER
                right_push.append(c)''',
    '''            elif kind is JoinType.LEFT and refs <= rcols:
                if is_null_rejecting(c, rcols):
                    kind = JoinType.INNER
                    right_push.append(c)
                else:
                    stay_above.append(c)''',
)

sub(
    "src/querysmith/pushdown.py",
    '''            elif plan.kind is JoinType.LEFT:
                # BUG: Pushing L-only ON predicate into L filters out unmatched L rows!
                if refs <= lcols:
                    left_on.append(c)
                elif refs <= rcols:
                    right_on.append(c)
                else:
                    keep_on.append(c)''',
    '''            elif plan.kind is JoinType.LEFT:
                if refs <= rcols:
                    right_on.append(c)
                else:
                    keep_on.append(c)''',
)

sub(
    "src/querysmith/reorder.py",
    '''    if isinstance(plan, Join) and plan.kind in (JoinType.INNER, JoinType.LEFT):
        # BUG: Treats JoinType.LEFT as freely reorderable alongside JoinType.INNER,
        # discarding the outer-join barrier and join kind!''',
    '''    if isinstance(plan, Join) and plan.kind is JoinType.INNER:''',
)

sub(
    "src/querysmith/reorder.py",
    '''    if isinstance(plan, Join):
        if plan.kind in (JoinType.INNER, JoinType.LEFT):''',
    '''    if isinstance(plan, Join):
        if plan.kind is JoinType.INNER:''',
)

sub(
    "src/querysmith/executor.py",
    '''        # BUG: Indexes None keys directly into the hash table, treating NULL = NULL as equal!
        for rr in rrows:
            rkey = tuple(rr[k] for k in plan.right_keys)
            buckets.setdefault(rkey, []).append(rr)

        out: list[Row] = []
        null_right = {c: None for c in plan.right_columns}
        for lr in lrows:
            lkey = tuple(lr[k] for k in plan.left_keys)
            candidates = buckets.get(lkey, [])''',
    '''        for rr in rrows:
            rkey = tuple(rr[k] for k in plan.right_keys)
            if any(v is None for v in rkey):
                continue
            buckets.setdefault(rkey, []).append(rr)

        out: list[Row] = []
        null_right = {c: None for c in plan.right_columns}
        for lr in lrows:
            lkey = tuple(lr[k] for k in plan.left_keys)
            candidates = [] if any(v is None for v in lkey) else buckets.get(lkey, [])''',
)
PYEOF

cat > tests/test_outer_join_and_null_regression.py <<'PYEOF'
"""Regression tests for QuerySmith #319: outer-join pushdown, barriers, and NULL HashJoin."""
from querysmith import (
    And,
    BinOp,
    Catalog,
    Coalesce,
    Col,
    Filter,
    IsNull,
    Join,
    JoinType,
    Lit,
    Scan,
    execute_logical,
    execute_physical,
    optimize,
)


def _norm(rows):
    return sorted((tuple(sorted((k, (v is None, repr(v))) for k, v in r.items())) for r in rows))


def test_left_join_non_null_rejecting_filter_and_null_keys():
    cat = Catalog.from_json()
    db = {
        "customers": [
            {"cust_id": 1, "region": "US", "tier": "G", "referrer_id": None},
            {"cust_id": 2, "region": "EU", "tier": "S", "referrer_id": 1},
            {"cust_id": 3, "region": "US", "tier": "B", "referrer_id": None},
        ],
        "orders": [
            {"order_id": 10, "cust_id": 1, "status": "PAID", "total_cents": 100, "coupon_code": None},
            {"order_id": 11, "cust_id": None, "status": "PAID", "total_cents": 200, "coupon_code": None},
        ],
        "returns": [
            {"return_id": 100, "order_id": 10, "reason": None, "refund_cents": 50},
        ],
    }

    anti_left = Filter(
        IsNull(Col("o.order_id")),
        Join(
            JoinType.LEFT,
            Scan("customers", "c"),
            Scan("orders", "o"),
            BinOp("=", Col("c.cust_id"), Col("o.cust_id")),
        ),
    )
    assert _norm(execute_physical(optimize(anti_left, cat), db)) == _norm(execute_logical(anti_left, db))

    coalesce_left = Filter(
        BinOp("=", Coalesce((Col("o.status"), Lit("NONE"))), Lit("NONE")),
        Join(
            JoinType.LEFT,
            Scan("customers", "c"),
            Scan("orders", "o"),
            BinOp("=", Col("c.cust_id"), Col("o.cust_id")),
        ),
    )
    assert _norm(execute_physical(optimize(coalesce_left, cat), db)) == _norm(execute_logical(coalesce_left, db))

    mixed = Join(
        JoinType.LEFT,
        Scan("customers", "c"),
        Join(
            JoinType.INNER,
            Scan("orders", "o"),
            Scan("returns", "r"),
            BinOp("=", Col("o.order_id"), Col("r.order_id")),
        ),
        And(
            BinOp("=", Col("c.cust_id"), Col("o.cust_id")),
            BinOp("=", Col("c.region"), Lit("US")),
        ),
    )
    assert _norm(execute_physical(optimize(mixed, cat), db)) == _norm(execute_logical(mixed, db))
PYEOF
