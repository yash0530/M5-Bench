"""Tests for cost-based DP reordering of pure inner joins."""
from querysmith import (
    And,
    BinOp,
    Catalog,
    Col,
    Filter,
    Join,
    JoinType,
    Lit,
    Scan,
    execute_logical,
    execute_physical,
    optimize,
)
from querysmith.explain import count_operators, format_physical_plan


def _db():
    return {
        "customers": [
            {"cust_id": 1, "region": "US", "tier": "GOLD", "referrer_id": 99},
            {"cust_id": 2, "region": "EU", "tier": "SILVER", "referrer_id": 99},
        ],
        "orders": [
            {"order_id": 100, "cust_id": 1, "status": "PAID", "total_cents": 900, "coupon_code": "A"},
            {"order_id": 101, "cust_id": 2, "status": "PAID", "total_cents": 400, "coupon_code": "B"},
        ],
        "lineitems": [
            {"line_id": 1000, "order_id": 100, "supp_id": 10, "qty": 3, "discount_bps": 0},
            {"line_id": 1001, "order_id": 100, "supp_id": 20, "qty": 1, "discount_bps": 5},
            {"line_id": 1002, "order_id": 101, "supp_id": 10, "qty": 2, "discount_bps": 0},
        ],
        "suppliers": [
            {"supp_id": 10, "country": "DE", "rating": 5},
            {"supp_id": 20, "country": "US", "rating": 4},
        ],
    }


def test_four_way_inner_join_reorders_and_matches_logical():
    cat = Catalog.from_json()
    db = _db()
    # Unoptimized order joins lineitems (160k) x orders (40k) before filtering suppliers (400)
    plan = Filter(
        BinOp("=", Col("s.country"), Lit("DE")),
        Join(
            JoinType.INNER,
            Join(
                JoinType.INNER,
                Join(
                    JoinType.INNER,
                    Scan("lineitems", "l"),
                    Scan("orders", "o"),
                    BinOp("=", Col("l.order_id"), Col("o.order_id")),
                ),
                Scan("customers", "c"),
                BinOp("=", Col("o.cust_id"), Col("c.cust_id")),
            ),
            Scan("suppliers", "s"),
            BinOp("=", Col("l.supp_id"), Col("s.supp_id")),
        ),
    )
    phys = optimize(plan, cat)
    counts = count_operators(phys)
    assert counts.get("HashJoin", 0) == 3
    assert "SeqScan(" in format_physical_plan(phys)

    exp = sorted(execute_logical(plan, db), key=lambda r: r["l.line_id"])
    got = sorted(execute_physical(phys, db), key=lambda r: r["l.line_id"])
    assert got == exp
    assert [r["l.line_id"] for r in got] == [1000, 1002]
