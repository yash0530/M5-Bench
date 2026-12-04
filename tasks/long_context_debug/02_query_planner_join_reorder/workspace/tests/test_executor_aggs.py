"""Tests for aggregation, sorting, and semi/anti joins without NULL keys."""
from querysmith import (
    AggFunc,
    AggSpec,
    Aggregate,
    BinOp,
    Catalog,
    Col,
    Join,
    JoinType,
    Scan,
    Sort,
    execute_logical,
    execute_physical,
    optimize,
)


def _db():
    return {
        "customers": [
            {"cust_id": 1, "region": "US", "tier": "GOLD", "referrer_id": 2},
            {"cust_id": 2, "region": "US", "tier": "SILVER", "referrer_id": 1},
            {"cust_id": 3, "region": "EU", "tier": "BRONZE", "referrer_id": 1},
        ],
        "orders": [
            {"order_id": 10, "cust_id": 1, "status": "PAID", "total_cents": 100, "coupon_code": "X"},
            {"order_id": 11, "cust_id": 1, "status": "PAID", "total_cents": 250, "coupon_code": "Y"},
            {"order_id": 12, "cust_id": 2, "status": "OPEN", "total_cents": 400, "coupon_code": "Z"},
        ],
    }


def test_aggregate_and_sort():
    cat = Catalog.from_json()
    db = _db()
    plan = Sort(
        (("c.region", True),),
        Aggregate(
            ("c.region",),
            (AggSpec(AggFunc.SUM, "o.total_cents", "sum_cents"), AggSpec(AggFunc.COUNT, None, "cnt")),
            Join(
                JoinType.INNER,
                Scan("customers", "c"),
                Scan("orders", "o"),
                BinOp("=", Col("c.cust_id"), Col("o.cust_id")),
            ),
        ),
    )
    phys = optimize(plan, cat)
    assert execute_physical(phys, db) == execute_logical(plan, db)


def test_semi_and_anti_join_non_null_keys():
    cat = Catalog.from_json()
    db = _db()
    semi = Sort(
        (("c.cust_id", True),),
        Join(
            JoinType.SEMI,
            Scan("customers", "c"),
            Scan("orders", "o"),
            BinOp("=", Col("c.cust_id"), Col("o.cust_id")),
        ),
    )
    anti = Sort(
        (("c.cust_id", True),),
        Join(
            JoinType.ANTI,
            Scan("customers", "c"),
            Scan("orders", "o"),
            BinOp("=", Col("c.cust_id"), Col("o.cust_id")),
        ),
    )
    assert [r["c.cust_id"] for r in execute_physical(optimize(semi, cat), db)] == [1, 2]
    assert [r["c.cust_id"] for r in execute_physical(optimize(anti, cat), db)] == [3]
