"""Tests for SQL three-valued logic expressions and catalog cardinality."""
from querysmith import (
    And,
    BinOp,
    Catalog,
    Coalesce,
    Col,
    IsNull,
    Lit,
    Not,
    Or,
    Scan,
    Filter,
    collect_alias_map,
    estimate_rows,
    estimate_selectivity,
    eval_expr,
    eval_predicate,
)


def test_three_valued_logic_truth_table():
    row = {"a": 5, "b": None, "c": 10}
    assert eval_expr(BinOp("=", Col("a"), Lit(5)), row) is True
    assert eval_expr(BinOp("=", Col("b"), Lit(5)), row) is None
    assert eval_expr(BinOp("=", Col("b"), Col("b")), row) is None

    assert eval_expr(And(BinOp("=", Col("a"), Lit(1)), BinOp("=", Col("b"), Lit(5))), row) is False
    assert eval_expr(And(BinOp("=", Col("a"), Lit(5)), BinOp("=", Col("b"), Lit(5))), row) is None
    assert eval_expr(Or(BinOp("=", Col("a"), Lit(5)), BinOp("=", Col("b"), Lit(5))), row) is True
    assert eval_expr(Or(BinOp("=", Col("a"), Lit(1)), BinOp("=", Col("b"), Lit(5))), row) is None

    assert eval_expr(Not(BinOp("=", Col("b"), Lit(5))), row) is None
    assert eval_expr(IsNull(Col("b")), row) is True
    assert eval_expr(IsNull(Col("b"), negated=True), row) is False
    assert eval_expr(Coalesce((Col("b"), Col("c"), Lit(0))), row) == 10
    assert eval_predicate(BinOp("=", Col("b"), Lit(5)), row) is False


def test_catalog_and_cardinality_estimates():
    cat = Catalog.from_json()
    assert cat.table("orders").row_count == 40000
    aliases = collect_alias_map(Scan("orders", "o"))
    assert aliases == {"o": "orders"}
    sel = estimate_selectivity(BinOp("=", Col("o.status"), Lit("PAID")), cat, aliases)
    assert 0.2 <= sel <= 0.3
    est = estimate_rows(Filter(BinOp("=", Col("o.status"), Lit("PAID")), Scan("orders", "o")), cat)
    assert 9000 <= est <= 12000
