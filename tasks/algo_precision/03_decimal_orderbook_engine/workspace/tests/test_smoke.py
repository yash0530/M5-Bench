"""Public smoke tests for orderbook (basic integer GTC limit matching and cancel)."""

from decimal import Decimal

from orderbook import OrderBook


def test_basic_gtc_matching_and_cancel():
    ob = OrderBook()
    r1 = ob.submit_order("s1", "SELL", 100, 10)
    assert r1.status == "RESTING"
    r2 = ob.submit_order("b1", "BUY", 105, 4)
    assert r2.status == "FILLED"
    assert len(r2.fills) == 1
    assert r2.fills[0].price == Decimal("100")
    assert r2.fills[0].qty == Decimal("4")
    assert ob.best_ask() == Decimal("100")
    assert ob.depth("SELL") == [(Decimal("100"), Decimal("6"))]
    assert ob.cancel_order("s1") is True
    assert ob.best_ask() is None
