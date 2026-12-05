#!/usr/bin/env bash
set -euo pipefail

cat > src/orderbook/engine.py <<'PYEOF'
"""Exact Decimal price-time priority limit-order book matching engine."""

from __future__ import annotations

import heapq
from collections import deque
from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Literal

Side = Literal["BUY", "SELL"]
TimeInForce = Literal["GTC", "IOC", "FOK", "POST_ONLY"]
OrderStatus = Literal["FILLED", "PARTIAL", "RESTING", "CANCELLED", "REJECTED"]

ZERO = Decimal(0)


def _parse_pos_decimal(val: Decimal | int | str, name: str) -> Decimal:
    if isinstance(val, (bool, float)):
        raise TypeError(f"{name} must be Decimal, int, or str")
    d = val if isinstance(val, Decimal) else Decimal(str(val))
    if not d.is_finite() or d <= ZERO:
        raise ValueError(f"{name} must be finite and > 0")
    return d


@dataclass(frozen=True)
class Fill:
    maker_order_id: str
    taker_order_id: str
    price: Decimal
    qty: Decimal
    quote_amount: Decimal


@dataclass(frozen=True)
class OrderResult:
    order_id: str
    status: OrderStatus
    filled_qty: Decimal
    remaining_qty: Decimal
    fills: tuple[Fill, ...]


@dataclass(frozen=True)
class RestingOrder:
    order_id: str
    side: Side
    price: Decimal
    remaining_qty: Decimal
    seq: int


@dataclass
class _Entry:
    order_id: str
    side: Side
    price: Decimal
    remaining_qty: Decimal
    seq: int


class OrderBook:
    """Exact Decimal FIFO price-time priority limit-order book."""

    def __init__(self) -> None:
        self._seq = 0
        self._orders: dict[str, _Entry] = {}
        self._bids_heap: list[Decimal] = []
        self._asks_heap: list[Decimal] = []
        self._bid_levels: dict[Decimal, deque[tuple[str, int]]] = {}
        self._ask_levels: dict[Decimal, deque[tuple[str, int]]] = {}
        self._bid_level_qty: dict[Decimal, Decimal] = {}
        self._ask_level_qty: dict[Decimal, Decimal] = {}
        self._submitted_buy = ZERO
        self._submitted_sell = ZERO
        self._cancelled_buy = ZERO
        self._cancelled_sell = ZERO
        self._resting_buy = ZERO
        self._resting_sell = ZERO
        self._executed_base = ZERO
        self._executed_quote = ZERO

    def _best_price(self, side: Side) -> Decimal | None:
        is_buy = side == "BUY"
        heap = self._bids_heap if is_buy else self._asks_heap
        level_qty = self._bid_level_qty if is_buy else self._ask_level_qty
        while heap:
            p = -heap[0] if is_buy else heap[0]
            if level_qty.get(p, ZERO) > ZERO:
                return p
            heapq.heappop(heap)
        return None

    def best_bid(self) -> Decimal | None:
        return self._best_price("BUY")

    def best_ask(self) -> Decimal | None:
        return self._best_price("SELL")

    def depth(self, side: Side) -> list[tuple[Decimal, Decimal]]:
        if side not in ("BUY", "SELL"):
            raise ValueError(f"invalid side: {side}")
        level_qty = self._bid_level_qty if side == "BUY" else self._ask_level_qty
        prices = sorted((p for p, q in level_qty.items() if q > ZERO), reverse=(side == "BUY"))
        return [(p, level_qty[p]) for p in prices]

    def get_order(self, order_id: str) -> RestingOrder | None:
        e = self._orders.get(order_id)
        if e is None:
            return None
        return RestingOrder(e.order_id, e.side, e.price, e.remaining_qty, e.seq)

    def _has_fok_liquidity(self, side: Side, limit_price: Decimal, needed: Decimal) -> bool:
        is_buy = side == "BUY"
        heap = self._asks_heap if is_buy else self._bids_heap
        level_qty = self._ask_level_qty if is_buy else self._bid_level_qty
        seen: set[Decimal] = set()
        popped: list[Decimal] = []
        avail = ZERO
        try:
            while heap:
                raw = heap[0]
                p = raw if is_buy else -raw
                if (is_buy and p > limit_price) or (not is_buy and p < limit_price):
                    break
                heapq.heappop(heap)
                if p in seen:
                    continue
                q = level_qty.get(p, ZERO)
                if q > ZERO:
                    seen.add(p)
                    popped.append(raw)
                    with localcontext() as ctx:
                        ctx.prec = 64
                        avail += q
                    if avail >= needed:
                        return True
            return avail >= needed
        finally:
            for raw in popped:
                heapq.heappush(heap, raw)

    def _add_resting(self, order_id: str, side: Side, price: Decimal, qty: Decimal) -> None:
        self._seq += 1
        entry = _Entry(order_id, side, price, qty, self._seq)
        self._orders[order_id] = entry
        if side == "BUY":
            levels, level_qty, heap = self._bid_levels, self._bid_level_qty, self._bids_heap
            heap_key = -price
            self._resting_buy += qty
        else:
            levels, level_qty, heap = self._ask_levels, self._ask_level_qty, self._asks_heap
            heap_key = price
            self._resting_sell += qty

        if level_qty.get(price, ZERO) == ZERO:
            heapq.heappush(heap, heap_key)
            levels[price] = deque()
            level_qty[price] = ZERO
        levels[price].append((order_id, self._seq))
        with localcontext() as ctx:
            ctx.prec = 64
            level_qty[price] += qty

    def submit_order(
        self,
        order_id: str,
        side: Side,
        price: Decimal | int | str,
        qty: Decimal | int | str,
        tif: TimeInForce = "GTC",
    ) -> OrderResult:
        if side not in ("BUY", "SELL"):
            raise ValueError(f"invalid side: {side}")
        if tif not in ("GTC", "IOC", "FOK", "POST_ONLY"):
            raise ValueError(f"invalid tif: {tif}")
        if order_id in self._orders:
            raise ValueError(f"duplicate active order_id: {order_id}")

        px = _parse_pos_decimal(price, "price")
        q = _parse_pos_decimal(qty, "qty")

        opp_side: Side = "SELL" if side == "BUY" else "BUY"
        opp_best = self._best_price(opp_side)
        crosses = opp_best is not None and ((px >= opp_best) if side == "BUY" else (px <= opp_best))

        if tif == "POST_ONLY" and crosses:
            return OrderResult(order_id, "REJECTED", ZERO, q, ())

        if tif == "FOK" and (not crosses or not self._has_fok_liquidity(side, px, q)):
            return OrderResult(order_id, "CANCELLED", ZERO, q, ())

        with localcontext() as ctx:
            ctx.prec = 64
            if side == "BUY":
                self._submitted_buy += q
            else:
                self._submitted_sell += q

            rem = q
            fills: list[Fill] = []
            opp_levels = self._ask_levels if side == "BUY" else self._bid_levels
            opp_lqty = self._ask_level_qty if side == "BUY" else self._bid_level_qty
            opp_heap = self._asks_heap if side == "BUY" else self._bids_heap

            while rem > ZERO:
                best_p = self._best_price(opp_side)
                if best_p is None:
                    break
                if (side == "BUY" and best_p > px) or (side == "SELL" and best_p < px):
                    break
                dq = opp_levels[best_p]
                while dq and rem > ZERO:
                    maker_id, maker_seq = dq[0]
                    maker = self._orders.get(maker_id)
                    if maker is None or maker.seq != maker_seq:
                        dq.popleft()
                        continue
                    trade_q = rem if rem <= maker.remaining_qty else maker.remaining_qty
                    quote_amt = best_p * trade_q
                    maker.remaining_qty -= trade_q
                    rem -= trade_q
                    opp_lqty[best_p] -= trade_q
                    if maker.side == "BUY":
                        self._resting_buy -= trade_q
                    else:
                        self._resting_sell -= trade_q
                    self._executed_base += trade_q
                    self._executed_quote += quote_amt
                    fills.append(Fill(maker_id, order_id, best_p, trade_q, quote_amt))
                    if maker.remaining_qty == ZERO:
                        dq.popleft()
                        del self._orders[maker_id]
                if opp_lqty[best_p] == ZERO:
                    del opp_lqty[best_p]
                    del opp_levels[best_p]
                    if opp_heap:
                        heapq.heappop(opp_heap)

            filled = q - rem

        if tif == "IOC":
            with localcontext() as ctx:
                ctx.prec = 64
                if rem > ZERO:
                    if side == "BUY":
                        self._cancelled_buy += rem
                    else:
                        self._cancelled_sell += rem
            status: OrderStatus = "FILLED" if rem == ZERO else ("PARTIAL" if filled > ZERO else "CANCELLED")
            return OrderResult(order_id, status, filled, rem, tuple(fills))

        if rem > ZERO:
            self._add_resting(order_id, side, px, rem)
            status = "PARTIAL" if filled > ZERO else "RESTING"
        else:
            status = "FILLED"
        return OrderResult(order_id, status, filled, rem, tuple(fills))

    def cancel_order(self, order_id: str) -> bool:
        e = self._orders.pop(order_id, None)
        if e is None:
            return False
        with localcontext() as ctx:
            ctx.prec = 64
            if e.side == "BUY":
                self._resting_buy -= e.remaining_qty
                self._cancelled_buy += e.remaining_qty
                self._bid_level_qty[e.price] -= e.remaining_qty
                if self._bid_level_qty[e.price] == ZERO:
                    del self._bid_level_qty[e.price]
                    del self._bid_levels[e.price]
            else:
                self._resting_sell -= e.remaining_qty
                self._cancelled_sell += e.remaining_qty
                self._ask_level_qty[e.price] -= e.remaining_qty
                if self._ask_level_qty[e.price] == ZERO:
                    del self._ask_level_qty[e.price]
                    del self._ask_levels[e.price]
        return True

    def replace_order(
        self,
        order_id: str,
        new_price: Decimal | int | str | None = None,
        new_qty: Decimal | int | str | None = None,
    ) -> OrderResult:
        e = self._orders.get(order_id)
        if e is None:
            raise KeyError(order_id)
        target_p = e.price if new_price is None else _parse_pos_decimal(new_price, "new_price")
        target_q = e.remaining_qty if new_qty is None else _parse_pos_decimal(new_qty, "new_qty")

        if target_p == e.price and target_q <= e.remaining_qty:
            with localcontext() as ctx:
                ctx.prec = 64
                delta = e.remaining_qty - target_q
                if delta > ZERO:
                    e.remaining_qty = target_q
                    if e.side == "BUY":
                        self._resting_buy -= delta
                        self._cancelled_buy += delta
                        self._bid_level_qty[e.price] -= delta
                    else:
                        self._resting_sell -= delta
                        self._cancelled_sell += delta
                        self._ask_level_qty[e.price] -= delta
            return OrderResult(order_id, "RESTING", ZERO, target_q, ())

        side = e.side
        self.cancel_order(order_id)
        return self.submit_order(order_id, side, target_p, target_q, tif="GTC")

    def audit_totals(self) -> dict[str, Decimal]:
        return {
            "submitted_buy_qty": self._submitted_buy,
            "submitted_sell_qty": self._submitted_sell,
            "cancelled_buy_qty": self._cancelled_buy,
            "cancelled_sell_qty": self._cancelled_sell,
            "resting_buy_qty": self._resting_buy,
            "resting_sell_qty": self._resting_sell,
            "executed_base_qty": self._executed_base,
            "executed_quote_amount": self._executed_quote,
        }
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for Decimal precision, TIF semantics, and replace priority."""

from decimal import Decimal

from orderbook import OrderBook


def test_decimal_zero_drift_conservation():
    ob = OrderBook()
    ob.submit_order("s1", "SELL", Decimal("0.1"), Decimal("0.1"))
    ob.submit_order("s2", "SELL", Decimal("0.1"), Decimal("0.2"))
    res = ob.submit_order("b1", "BUY", Decimal("0.1"), Decimal("0.3"))
    assert res.status == "FILLED"
    assert res.filled_qty == Decimal("0.3")
    totals = ob.audit_totals()
    assert totals["executed_base_qty"] == Decimal("0.3")
    assert totals["executed_quote_amount"] == Decimal("0.03")
    assert totals["resting_sell_qty"] == Decimal("0")


def test_fok_and_post_only_no_mutation():
    ob = OrderBook()
    ob.submit_order("s1", "SELL", Decimal("10.00"), Decimal("5"))
    # FOK asking for 6 when only 5 available must not mutate book
    fok = ob.submit_order("b_fok", "BUY", Decimal("10.00"), Decimal("6"), tif="FOK")
    assert fok.status == "CANCELLED"
    assert fok.fills == ()
    assert ob.depth("SELL") == [(Decimal("10.00"), Decimal("5"))]

    # POST_ONLY at equal price >= best_ask must reject without mutating
    po = ob.submit_order("b_po", "BUY", Decimal("10.00"), Decimal("2"), tif="POST_ONLY")
    assert po.status == "REJECTED"
    assert ob.depth("BUY") == []


def test_downsize_retains_priority_vs_upsize_loses_priority():
    ob = OrderBook()
    ob.submit_order("b1", "BUY", Decimal("100"), Decimal("10"))
    ob.submit_order("b2", "BUY", Decimal("100"), Decimal("10"))

    # Downsize b1 from 10 -> 4: keeps priority ahead of b2
    ob.replace_order("b1", new_qty=Decimal("4"))
    fill1 = ob.submit_order("s1", "SELL", Decimal("100"), Decimal("5"))
    assert [f.maker_order_id for f in fill1.fills] == ["b1", "b2"]
    assert fill1.fills[0].qty == Decimal("4")

    # Upsize b2 (remaining 9) -> 12 after b3 joins: loses priority behind b3
    ob.submit_order("b3", "BUY", Decimal("100"), Decimal("5"))
    ob.replace_order("b2", new_qty=Decimal("12"))
    fill2 = ob.submit_order("s2", "SELL", Decimal("100"), Decimal("6"))
    assert [f.maker_order_id for f in fill2.fills] == ["b3", "b2"]
PYEOF
