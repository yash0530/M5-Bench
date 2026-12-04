"""Tests for inner-join predicate pushdown and projection pruning."""
from querysmith import (
    BinOp,
    Catalog,
    Col,
    Filter,
    Join,
    JoinType,
    Lit,
    Project,
    Scan,
    execute_logical,
    execute_physical,
    optimize,
)


def _sample_db():
    return {
        "customers": [
            {"cust_id": 1, "region": "US", "tier": "GOLD", "referrer_id": None},
            {"cust_id": 2, "region": "EU", "tier": "SILVER", "referrer_id": 1},
            {"cust_id": 3, "region": "US", "tier": "BRONZE", "referrer_id": 1},
        ],
        "orders": [
            {"order_id": 10, "cust_id": 1, "status": "PAID", "total_cents": 5000, "coupon_code": None},
            {"order_id": 11, "cust_id": 2, "status": "OPEN", "total_cents": 2000, "coupon_code": "SAVE10"},
            {"order_id": 12, "cust_id": 1, "status": "PAID", "total_cents": 3000, "coupon_code": None},
        ],
    }


def test_inner_join_pushdown_and_projection():
    cat = Catalog.from_json()
    db = _sample_db()
    plan = Project(
        (("cid", Col("c.cust_id")), ("oid", Col("o.order_id")), ("tot", Col("o.total_cents"))),
        Filter(
            BinOp("=", Col("c.region"), Lit("US")),
            Join(
                JoinType.INNER,
                Scan("customers", "c"),
                Scan("orders", "o"),
                BinOp("=", Col("c.cust_id"), Col("o.cust_id")),
            ),
        ),
    )
    phys = optimize(plan, cat)
    expected = sorted(execute_logical(plan, db), key=lambda r: r["oid"])
    actual = sorted(execute_physical(phys, db), key=lambda r: r["oid"])
    assert actual == expected == [
        {"cid": 1, "oid": 10, "tot": 5000},
        {"cid": 1, "oid": 12, "tot": 3000},
    ]
