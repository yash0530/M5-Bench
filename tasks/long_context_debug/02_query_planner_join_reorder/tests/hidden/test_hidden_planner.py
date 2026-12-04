"""Hidden ground-truth tests for QuerySmith #319 (never shipped to agent)."""
import random

import pytest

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
    Not,
    Or,
    Project,
    Scan,
    execute_logical,
    execute_physical,
    is_null_rejecting,
    optimize,
)


def _norm(rows):
    return sorted(
        (tuple(sorted((k, (v is None, repr(v))) for k, v in r.items())) for r in rows)
    )


def _rich_db():
    return {
        "customers": [
            {"cust_id": 1, "region": "US", "tier": "GOLD", "referrer_id": None},
            {"cust_id": 2, "region": "EU", "tier": "SILVER", "referrer_id": 1},
            {"cust_id": 3, "region": "US", "tier": None, "referrer_id": None},
            {"cust_id": 4, "region": "APAC", "tier": "BRONZE", "referrer_id": 2},
        ],
        "orders": [
            {"order_id": 10, "cust_id": 1, "status": "PAID", "total_cents": 500, "coupon_code": None},
            {"order_id": 11, "cust_id": 2, "status": "OPEN", "total_cents": 200, "coupon_code": "C1"},
            {"order_id": 12, "cust_id": None, "status": "PAID", "total_cents": 900, "coupon_code": None},
        ],
        "returns": [
            {"return_id": 100, "order_id": 10, "reason": "DAMAGED", "refund_cents": 500},
            {"return_id": 101, "order_id": None, "reason": None, "refund_cents": 100},
        ],
        "lineitems": [
            {"line_id": 1000, "order_id": 10, "supp_id": 1, "qty": 2, "discount_bps": 0},
            {"line_id": 1001, "order_id": 11, "supp_id": 2, "qty": 1, "discount_bps": None},
        ],
        "suppliers": [
            {"supp_id": 1, "country": "US", "rating": 5},
            {"supp_id": 2, "country": "DE", "rating": None},
        ],
    }


def test_is_null_rejecting_truth_cases():
    rcols = {"o.order_id", "o.status", "o.coupon_code"}
    assert is_null_rejecting(BinOp("=", Col("o.status"), Lit("PAID")), rcols)
    assert is_null_rejecting(IsNull(Col("o.order_id"), negated=True), rcols)
    assert is_null_rejecting(Not(IsNull(Col("o.order_id"))), rcols)
    assert is_null_rejecting(And(BinOp("=", Col("o.status"), Lit("PAID")), IsNull(Col("o.coupon_code"))), rcols)

    assert not is_null_rejecting(IsNull(Col("o.order_id")), rcols)
    assert not is_null_rejecting(Not(IsNull(Col("o.order_id"), negated=True)), rcols)
    assert not is_null_rejecting(BinOp("=", Coalesce((Col("o.status"), Lit("NONE"))), Lit("NONE")), rcols)
    assert not is_null_rejecting(Or(BinOp("=", Col("o.status"), Lit("PAID")), IsNull(Col("o.order_id"))), rcols)


@pytest.mark.parametrize(
    "post_filter",
    [
        IsNull(Col("o.order_id")),
        Not(IsNull(Col("o.order_id"), negated=True)),
        BinOp("=", Coalesce((Col("o.status"), Lit("NONE"))), Lit("NONE")),
        Or(BinOp("=", Col("o.status"), Lit("PAID")), IsNull(Col("o.order_id"))),
        BinOp("=", Col("o.status"), Lit("PAID")),  # null-rejecting case must still match!
    ],
)
def test_left_join_post_filters_match_logical(post_filter):
    cat = Catalog.from_json()
    db = _rich_db()
    plan = Filter(
        post_filter,
        Join(
            JoinType.LEFT,
            Scan("customers", "c"),
            Scan("orders", "o"),
            BinOp("=", Col("c.cust_id"), Col("o.cust_id")),
        ),
    )
    phys = optimize(plan, cat)
    assert _norm(execute_physical(phys, db)) == _norm(execute_logical(plan, db))


def test_left_join_with_left_predicate_in_on_clause():
    cat = Catalog.from_json()
    db = _rich_db()
    plan = Join(
        JoinType.LEFT,
        Scan("customers", "c"),
        Scan("orders", "o"),
        And(
            BinOp("=", Col("c.cust_id"), Col("o.cust_id")),
            BinOp("=", Col("c.region"), Lit("US")),
        ),
    )
    phys = optimize(plan, cat)
    assert _norm(execute_physical(phys, db)) == _norm(execute_logical(plan, db))


def test_mixed_inner_and_left_join_reordering_preserves_outer_semantics():
    cat = Catalog.from_json()
    db = _rich_db()

    # Case 1: (customers LEFT orders) INNER returns on customers.cust_id = 1 or orders.order_id = returns.order_id
    p1 = Join(
        JoinType.INNER,
        Join(
            JoinType.LEFT,
            Scan("customers", "c"),
            Scan("orders", "o"),
            BinOp("=", Col("c.cust_id"), Col("o.cust_id")),
        ),
        Scan("returns", "r"),
        BinOp("=", Col("o.order_id"), Col("r.order_id")),
    )
    assert _norm(execute_physical(optimize(p1, cat), db)) == _norm(execute_logical(p1, db))

    # Case 2: customers LEFT (orders INNER lineitems) — unmatched customers must NOT be lost
    p2 = Join(
        JoinType.LEFT,
        Scan("customers", "c"),
        Join(
            JoinType.INNER,
            Scan("orders", "o"),
            Scan("lineitems", "l"),
            BinOp("=", Col("o.order_id"), Col("l.order_id")),
        ),
        BinOp("=", Col("c.cust_id"), Col("o.cust_id")),
    )
    assert _norm(execute_physical(optimize(p2, cat), db)) == _norm(execute_logical(p2, db))

    # Case 3: ((customers LEFT orders) LEFT returns) INNER (suppliers) via c.region = s.country
    p3 = Join(
        JoinType.INNER,
        Join(
            JoinType.LEFT,
            Join(
                JoinType.LEFT,
                Scan("customers", "c"),
                Scan("orders", "o"),
                BinOp("=", Col("c.cust_id"), Col("o.cust_id")),
            ),
            Scan("returns", "r"),
            BinOp("=", Col("o.order_id"), Col("r.order_id")),
        ),
        Scan("suppliers", "s"),
        BinOp("=", Col("c.region"), Col("s.country")),
    )
    assert _norm(execute_physical(optimize(p3, cat), db)) == _norm(execute_logical(p3, db))


def test_hash_join_does_not_match_null_keys():
    cat = Catalog.from_json()
    db = _rich_db()
    for kind in (JoinType.INNER, JoinType.LEFT, JoinType.SEMI, JoinType.ANTI):
        # customers.referrer_id has None, orders.cust_id has None!
        plan = Join(
            kind,
            Scan("customers", "c"),
            Scan("orders", "o"),
            BinOp("=", Col("c.referrer_id"), Col("o.cust_id")),
        )
        phys = optimize(plan, cat)
        assert _norm(execute_physical(phys, db)) == _norm(execute_logical(plan, db)), kind

        # Self-nullable join orders.order_id = returns.order_id vs returns.order_id has None
        plan2 = Join(
            kind,
            Scan("returns", "r"),
            Scan("orders", "o"),
            BinOp("=", Col("r.order_id"), Col("o.cust_id")),
        )
        assert _norm(execute_physical(optimize(plan2, cat), db)) == _norm(execute_logical(plan2, db)), kind


def test_randomized_mixed_join_equivalence():
    cat = Catalog.from_json()
    rng = random.Random(319)
    db = {
        "customers": [
            {"cust_id": i if i % 4 else None, "region": rng.choice(["US", "EU", None]), "tier": "G", "referrer_id": rng.choice([1, 2, None])}
            for i in range(1, 13)
        ],
        "orders": [
            {"order_id": i, "cust_id": rng.choice([1, 2, 3, 5, None]), "status": rng.choice(["PAID", "OPEN", None]), "total_cents": i * 10, "coupon_code": None}
            for i in range(1, 16)
        ],
        "returns": [
            {"return_id": i, "order_id": rng.choice([1, 2, 4, None]), "reason": rng.choice(["DAMAGED", None]), "refund_cents": 50}
            for i in range(1, 10)
        ],
    }
    for trial in range(40):
        j1 = Join(
            rng.choice([JoinType.INNER, JoinType.LEFT]),
            Scan("customers", "c"),
            Scan("orders", "o"),
            BinOp("=", Col("c.cust_id"), Col("o.cust_id")),
        )
        j2 = Join(
            rng.choice([JoinType.INNER, JoinType.LEFT]),
            j1,
            Scan("returns", "r"),
            BinOp("=", Col("o.order_id"), Col("r.order_id")),
        )
        pred = rng.choice([
            IsNull(Col("r.return_id")),
            IsNull(Col("o.order_id")),
            BinOp("=", Coalesce((Col("r.reason"), Lit("NONE"))), Lit("NONE")),
            And(BinOp("=", Col("c.region"), Lit("US")), IsNull(Col("o.status"))),
            Or(BinOp("=", Col("o.status"), Lit("PAID")), IsNull(Col("r.return_id"))),
        ])
        plan = Project((("cid", Col("c.cust_id")), ("oid", Col("o.order_id")), ("rid", Col("r.return_id"))), Filter(pred, j2))
        assert _norm(execute_physical(optimize(plan, cat), db)) == _norm(execute_logical(plan, db)), f"trial {trial}"
