"""Limit-order book matching engine (buggy float/TIF/priority initial implementation)."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

Side = Literal["BUY", "SELL"]
TimeInForce = Literal["GTC", "IOC", "FOK", "POST_ONLY"]
OrderStatus = Literal["FILLED", "PARTIAL", "RESTING", "CANCELLED", "REJECTED"]

ZERO = Decimal(0)


def _to_float_pos(val: Decimal | int | str, name: str) -> float:
    if isinstance(val, (bool, float)):
        raise TypeError(f"{name} must be Decimal, int, or str")
    d = val if isinstance(val, Decimal) else Decimal(str(val))
    if not d.is_finite() or d <= 0:
        raise ValueError(f"{name} must be finite and > 0")
    return float(d)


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
    price: float
    remaining_qty: float
    seq: int


class OrderBook:
    """In-memory order book (buggy: uses float, broken FOK/POST_ONLY/replace)."""

    def __init__(self) -> None:
        self._seq = 0
        self._orders: dict[str, _Entry] = {}
        self._bids: dict[float, deque[_Entry]] = {}
        self._asks: dict[float, deque[_Entry]] = {}
        self._submitted_buy = 0.0
        self._submitted_sell = 0.0
        self._cancelled_buy = 0.0
        self._cancelled_sell = 0.0
        self._executed_base = 0.0
        self._executed_quote = 0.0

    def _best_bid_f(self) -> float | None:
        return max((p for p, q in self._bids.items() if q), default=None)

    def _best_ask_f(self) -> float | None:
        return min((p for p, q in self._asks.items() if q), default=None)

    def best_bid(self) -> Decimal | None:
        p = self._best_bid_f()
        return None if p is None else Decimal(str(p))

    def best_ask(self) -> Decimal | None:
        p = self._best_ask_f()
        return None if p is None else Decimal(str(p))

    def depth(self, side: Side) -> list[tuple[Decimal, Decimal]]:
        if side not in ("BUY", "SELL"):
            raise ValueError(f"invalid side: {side}")
        book = self._bids if side == "BUY" else self._asks
        prices = sorted((p for p, q in book.items() if q), reverse=(side == "BUY"))
        return [(Decimal(str(p)), Decimal(str(sum(e.remaining_qty for e in book[p])))) for p in prices]

    def get_order(self, order_id: str) -> RestingOrder | None:
        e = self._orders.get(order_id)
        if e is None:
            return None
        return RestingOrder(
            e.order_id,
            e.side,
            Decimal(str(e.price)),
            Decimal(str(e.remaining_qty)),
            e.seq,
        )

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

        px = _to_float_pos(price, "price")
        q = _to_float_pos(qty, "qty")

        # Bug 1: POST_ONLY uses strict > / < instead of >= / <=
        if tif == "POST_ONLY":
            if side == "BUY":
                ba = self._best_ask_f()
                if ba is not None and px > ba:
                    return OrderResult(order_id, "REJECTED", ZERO, Decimal(str(q)), ())
            else:
                bb = self._best_bid_f()
                if bb is not None and px < bb:
                    return OrderResult(order_id, "REJECTED", ZERO, Decimal(str(q)), ())

        if side == "BUY":
            self._submitted_buy += q
        else:
            self._submitted_sell += q

        rem = q
        fills: list[Fill] = []
        opp = self._asks if side == "BUY" else self._bids

        # Bug 2: FOK mutates book directly instead of checking full liquidity first!
        while rem > 0:
            opp_prices = sorted((p for p, dq in opp.items() if dq), reverse=(side == "SELL"))
            if not opp_prices:
                break
            best_p = opp_prices[0]
            if (side == "BUY" and best_p > px) or (side == "SELL" and best_p < px):
                break
            dq = opp[best_p]
            maker = dq[0]
            trade_q = min(rem, maker.remaining_qty)
            maker.remaining_qty -= trade_q
            rem -= trade_q
            self._executed_base += trade_q
            self._executed_quote += best_p * trade_q
            fills.append(
                Fill(
                    maker.order_id,
                    order_id,
                    Decimal(str(best_p)),
                    Decimal(str(trade_q)),
                    Decimal(str(best_p * trade_q)),
                )
            )
            if maker.remaining_qty <= 0:
                dq.popleft()
                del self._orders[maker.order_id]
                if not dq:
                    del opp[best_p]

        filled = q - rem
        if tif == "FOK" and rem > 0:
            # Bug: book was already mutated, and just returns CANCELLED
            return OrderResult(order_id, "CANCELLED", ZERO, Decimal(str(q)), ())

        if tif == "IOC":
            if rem > 0:
                if side == "BUY":
                    self._cancelled_buy += rem
                else:
                    self._cancelled_sell += rem
            status: OrderStatus = "FILLED" if rem == 0 else ("PARTIAL" if filled > 0 else "CANCELLED")
            return OrderResult(order_id, status, Decimal(str(filled)), Decimal(str(rem)), tuple(fills))

        if rem > 0:
            self._seq += 1
            entry = _Entry(order_id, side, px, rem, self._seq)
            self._orders[order_id] = entry
            own = self._bids if side == "BUY" else self._asks
            own.setdefault(px, deque()).append(entry)
            status = "PARTIAL" if filled > 0 else "RESTING"
        else:
            status = "FILLED"
        return OrderResult(order_id, status, Decimal(str(filled)), Decimal(str(rem)), tuple(fills))

    def cancel_order(self, order_id: str) -> bool:
        e = self._orders.pop(order_id, None)
        if e is None:
            return False
        book = self._bids if e.side == "BUY" else self._asks
        dq = book.get(e.price)
        if dq is not None:
            book[e.price] = deque(item for item in dq if item.order_id != order_id)
            if not book[e.price]:
                del book[e.price]
        if e.side == "BUY":
            self._cancelled_buy += e.remaining_qty
        else:
            self._cancelled_sell += e.remaining_qty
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
        target_p = e.price if new_price is None else _to_float_pos(new_price, "new_price")
        target_q = e.remaining_qty if new_qty is None else _to_float_pos(new_qty, "new_qty")
        # Bug 3: always cancels and loses priority even on downsize!
        side = e.side
        self.cancel_order(order_id)
        return self.submit_order(order_id, side, str(target_p), str(target_q), tif="GTC")

    def audit_totals(self) -> dict[str, Decimal]:
        rest_buy = sum(e.remaining_qty for e in self._orders.values() if e.side == "BUY")
        rest_sell = sum(e.remaining_qty for e in self._orders.values() if e.side == "SELL")
        return {
            "submitted_buy_qty": Decimal(str(self._submitted_buy)),
            "submitted_sell_qty": Decimal(str(self._submitted_sell)),
            "cancelled_buy_qty": Decimal(str(self._cancelled_buy)),
            "cancelled_sell_qty": Decimal(str(self._cancelled_sell)),
            "resting_buy_qty": Decimal(str(rest_buy)),
            "resting_sell_qty": Decimal(str(rest_sell)),
            "executed_base_qty": Decimal(str(self._executed_base)),
            "executed_quote_amount": Decimal(str(self._executed_quote)),
        }
