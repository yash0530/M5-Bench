# orderbook

Exact `Decimal` fixed-point price-time priority (FIFO) limit-order book engine.

## Types & Validation

* `Side`: `"BUY"` or `"SELL"`
* `TimeInForce`: `"GTC"`, `"IOC"`, `"FOK"`, or `"POST_ONLY"`
* `OrderStatus`: `"FILLED"`, `"PARTIAL"`, `"RESTING"`, `"CANCELLED"`, `"REJECTED"`
* All prices and quantities accept `Decimal | int | str`. `float` and `bool`
  MUST raise `TypeError`. Non-finite or `<= 0` prices/quantities raise
  `ValueError`. Submitting a duplicate active `order_id` raises `ValueError`.
* `Fill(maker_order_id, taker_order_id, price, qty, quote_amount)`:
  `price` is always the **resting maker's limit price**, and
  `quote_amount = price * qty` (exact `Decimal`).

## Matching & Time-In-Force Semantics

* **Price-Time Priority**: `BUY` orders rest in descending price, then FIFO
  arrival order (`seq`); `SELL` orders rest in ascending price, then FIFO order.
  Incoming `BUY` matches resting `SELL` with `ask_price <= buy_price`; incoming
  `SELL` matches resting `BUY` with `bid_price >= sell_price`.
* `"GTC"`: Matches crossing liquidity; any remainder rests on the book
  (`"FILLED"`, `"PARTIAL"`, or `"RESTING"`).
* `"IOC"`: Matches crossing liquidity; any unfilled remainder is immediately
  cancelled (`"FILLED"`, `"PARTIAL"`, or `"CANCELLED"`). Never rests.
* `"FOK"`: All-or-nothing. If total crossing liquidity is `< qty`, the order
  causes **zero mutation** to the book and returns `"CANCELLED"` with 0 fills.
  Otherwise it fills completely (`"FILLED"`).
* `"POST_ONLY"`: Rejected (`"REJECTED"`, zero mutation) if it would cross
  (`BUY` with `price >= best_ask`, or `SELL` with `price <= best_bid`).
  Otherwise rests on the book (`"RESTING"`).

## Cancel & Replace

* `cancel_order(order_id) -> bool`: Removes an active resting order and
  returns `True`, or `False` if not active.
* `replace_order(order_id, new_price=None, new_qty=None) -> OrderResult`:
  Raises `KeyError` if `order_id` is not active.
  * **Downsize (Priority Retention)**: If `target_price == cur.price` and
    `target_qty <= cur.qty`, the order retains its **exact FIFO position** and
    `seq` at that price level (`status = "RESTING"`, `fills = ()`).
  * **Cancel-Replace (Priority Loss)**: If `target_price != cur.price` or
    `target_qty > cur.qty`, the old order is cancelled and re-submitted as a
    new `"GTC"` order with a fresh `seq` (matching immediately if crossing, else
    resting at the back of the FIFO queue).

## Conservation Invariant (`audit_totals()`)

`audit_totals()` returns a `dict[str, Decimal]` with keys:
`submitted_buy_qty`, `submitted_sell_qty`, `cancelled_buy_qty`,
`cancelled_sell_qty`, `resting_buy_qty`, `resting_sell_qty`,
`executed_base_qty`, `executed_quote_amount`.
At all times:
* `submitted_buy_qty - cancelled_buy_qty == resting_buy_qty + executed_base_qty`
* `submitted_sell_qty - cancelled_sell_qty == resting_sell_qty + executed_base_qty`
