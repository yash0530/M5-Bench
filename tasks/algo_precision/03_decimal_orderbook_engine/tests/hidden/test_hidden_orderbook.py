"""Hidden precision, TIF, priority, invariant, and stress tests for orderbook."""

import random
import time
from decimal import Decimal

import pytest

from orderbook import OrderBook


def _assert_conservation(ob: OrderBook, all_fills_quote: Decimal) -> None:
    t = ob.audit_totals()
    assert t["submitted_buy_qty"] - t["cancelled_buy_qty"] == t["resting_buy_qty"] + t["executed_base_qty"]
    assert t["submitted_sell_qty"] - t["cancelled_sell_qty"] == t["resting_sell_qty"] + t["executed_base_qty"]
    assert t["executed_quote_amount"] == all_fills_quote
    bb, ba = ob.best_bid(), ob.best_ask()
    if bb is not None and ba is not None:
        assert bb < ba, f"crossed book invariant violated: {bb} >= {ba}"


def test_validation_and_float_rejection():
    ob = OrderBook()
    with pytest.raises(TypeError):
        ob.submit_order("x", "BUY", 1.5, 1)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        ob.submit_order("x", "BUY", 1, 0.1)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        ob.submit_order("x", "BUY", Decimal("0"), Decimal("1"))
    with pytest.raises(ValueError):
        ob.submit_order("x", "BUY", Decimal("1"), Decimal("-1"))

    ob.submit_order("o1", "BUY", Decimal("10"), Decimal("2"))
    with pytest.raises(ValueError):
        ob.submit_order("o1", "BUY", Decimal("10"), Decimal("2"))
    with pytest.raises(KeyError):
        ob.replace_order("missing", new_qty=1)


def test_decimal_precision_subcent_ticks():
    ob = OrderBook()
    quote = Decimal(0)
    # 0.1 + 0.2 + 0.00000001 exact fixed-point ticks
    ob.submit_order("s1", "SELL", Decimal("0.00000003"), Decimal("0.1"))
    ob.submit_order("s2", "SELL", Decimal("0.00000003"), Decimal("0.2"))
    ob.submit_order("s3", "SELL", Decimal("0.00000004"), Decimal("0.00000001"))

    res = ob.submit_order("b1", "BUY", Decimal("0.00000004"), Decimal("0.30000001"))
    assert res.status == "FILLED"
    assert res.filled_qty == Decimal("0.30000001")
    for f in res.fills:
        assert f.quote_amount == f.price * f.qty
        quote += f.quote_amount
    assert quote == Decimal("0.0000000090000004")
    _assert_conservation(ob, quote)


def test_ioc_fok_post_only_semantics():
    ob = OrderBook()
    quote = Decimal(0)
    ob.submit_order("s1", "SELL", Decimal("10.5"), Decimal("3"))
    ob.submit_order("s2", "SELL", Decimal("11.0"), Decimal("4"))

    # FOK insufficient across levels -> zero mutation
    r_fok_fail = ob.submit_order("b_fok1", "BUY", Decimal("11.0"), Decimal("8"), tif="FOK")
    assert r_fok_fail.status == "CANCELLED"
    assert r_fok_fail.fills == ()
    assert ob.depth("SELL") == [(Decimal("10.5"), Decimal("3")), (Decimal("11.0"), Decimal("4"))]

    # FOK sufficient across two levels -> FILLED
    r_fok_ok = ob.submit_order("b_fok2", "BUY", Decimal("11.0"), Decimal("5"), tif="FOK")
    assert r_fok_ok.status == "FILLED"
    assert [(f.maker_order_id, f.qty) for f in r_fok_ok.fills] == [("s1", Decimal("3")), ("s2", Decimal("2"))]
    quote += sum((f.quote_amount for f in r_fok_ok.fills), Decimal(0))

    # POST_ONLY at best_ask -> REJECTED
    r_po_reject = ob.submit_order("b_po1", "BUY", Decimal("11.0"), Decimal("1"), tif="POST_ONLY")
    assert r_po_reject.status == "REJECTED"

    # POST_ONLY strictly below best_ask -> RESTING
    r_po_rest = ob.submit_order("b_po2", "BUY", Decimal("10.9"), Decimal("2"), tif="POST_ONLY")
    assert r_po_rest.status == "RESTING"

    # IOC partial fill -> remainder cancelled, never rests
    r_ioc = ob.submit_order("b_ioc", "BUY", Decimal("11.0"), Decimal("5"), tif="IOC")
    assert r_ioc.status == "PARTIAL"
    assert r_ioc.filled_qty == Decimal("2")
    assert r_ioc.remaining_qty == Decimal("3")
    quote += sum((f.quote_amount for f in r_ioc.fills), Decimal(0))
    assert ob.best_ask() is None
    assert ob.depth("BUY") == [(Decimal("10.9"), Decimal("2"))]
    _assert_conservation(ob, quote)


def test_replace_downsize_vs_cancel_replace_crossing():
    ob = OrderBook()
    quote = Decimal(0)
    ob.submit_order("a1", "SELL", Decimal("50"), Decimal("10"))
    ob.submit_order("a2", "SELL", Decimal("50"), Decimal("10"))
    ob.submit_order("a3", "SELL", Decimal("50"), Decimal("10"))

    # Downsize a1 -> keeps FIFO ahead of a2, a3
    seq_before = ob.get_order("a1").seq  # type: ignore[union-attr]
    ob.replace_order("a1", new_qty=Decimal("3"))
    assert ob.get_order("a1").seq == seq_before  # type: ignore[union-attr]

    # Upsize a2 -> loses FIFO behind a3
    ob.replace_order("a2", new_qty=Decimal("12"))
    assert ob.get_order("a2").seq > ob.get_order("a3").seq  # type: ignore[union-attr]

    b = ob.submit_order("b1", "BUY", Decimal("50"), Decimal("15"))
    assert [(f.maker_order_id, f.qty) for f in b.fills] == [("a1", Decimal("3")), ("a3", Decimal("10")), ("a2", Decimal("2"))]
    quote += sum((f.quote_amount for f in b.fills), Decimal(0))

    # Price change on resting buy crosses resting ask
    ob.submit_order("b2", "BUY", Decimal("45"), Decimal("4"))
    rep = ob.replace_order("b2", new_price=Decimal("50"))
    assert rep.status == "FILLED"
    assert [(f.maker_order_id, f.qty) for f in rep.fills] == [("a2", Decimal("4"))]
    quote += sum((f.quote_amount for f in rep.fills), Decimal(0))
    _assert_conservation(ob, quote)


def test_randomized_property_and_throughput():
    rng = random.Random(202603)
    ob = OrderBook()
    quote = Decimal(0)
    active_ids: list[str] = []
    t0 = time.perf_counter()

    for i in range(6000):
        op = rng.random()
        if op < 0.72 or not active_ids:
            oid = f"ord_{i}"
            side = rng.choice(["BUY", "SELL"])
            px = Decimal(rng.randint(990, 1010)) / Decimal(10)
            qty = Decimal(rng.randint(1, 50)) / Decimal(100)
            tif = rng.choices(["GTC", "IOC", "FOK", "POST_ONLY"], weights=[60, 15, 15, 10])[0]
            res = ob.submit_order(oid, side, px, qty, tif=tif)  # type: ignore[arg-type]
            for f in res.fills:
                assert f.quote_amount == f.price * f.qty
                quote += f.quote_amount
            if res.status in ("RESTING", "PARTIAL") and tif in ("GTC", "POST_ONLY"):
                active_ids.append(oid)
        elif op < 0.86:
            oid = active_ids[rng.randrange(len(active_ids))]
            if ob.get_order(oid) is not None:
                ob.cancel_order(oid)
        else:
            oid = active_ids[rng.randrange(len(active_ids))]
            cur = ob.get_order(oid)
            if cur is not None:
                new_px = cur.price if rng.random() < 0.6 else Decimal(rng.randint(990, 1010)) / Decimal(10)
                new_q = Decimal(rng.randint(1, 60)) / Decimal(100)
                res = ob.replace_order(oid, new_price=new_px, new_qty=new_q)
                quote += sum((f.quote_amount for f in res.fills), Decimal(0))

        if i % 250 == 0:
            _assert_conservation(ob, quote)

    _assert_conservation(ob, quote)
    dt = time.perf_counter() - t0
    assert dt < 3.0, f"6000 orderbook operations took too long: {dt:.3f}s"
