"""Tests for static LogicalPlan schema and binding validation."""
import pytest

from querysmith import (
    AggFunc,
    AggSpec,
    Aggregate,
    BinOp,
    Catalog,
    Col,
    Filter,
    Join,
    JoinType,
    Lit,
    Scan,
    SchemaError,
)
from querysmith.validator import validate_logical_plan


def test_validator_accepts_valid_multi_join():
    cat = Catalog.from_json()
    plan = Aggregate(
        ("c.region",),
        (AggSpec(AggFunc.COUNT, "o.order_id", "cnt"),),
        Filter(
            BinOp("=", Col("o.status"), Lit("PAID")),
            Join(
                JoinType.INNER,
                Scan("customers", "c"),
                Scan("orders", "o"),
                BinOp("=", Col("c.cust_id"), Col("o.cust_id")),
            ),
        ),
    )
    assert validate_logical_plan(plan, cat) == ("c.region", "cnt")


def test_validator_rejects_unknown_column_and_ambiguous_join():
    cat = Catalog.from_json()
    bad_col = Filter(BinOp("=", Col("c.nonexistent"), Lit(1)), Scan("customers", "c"))
    with pytest.raises(SchemaError):
        validate_logical_plan(bad_col, cat)

    ambiguous = Join(
        JoinType.INNER,
        Scan("customers", "x"),
        Scan("orders", "x"),
        None,
    )
    with pytest.raises(SchemaError):
        validate_logical_plan(ambiguous, cat)
