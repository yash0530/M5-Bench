# orderbook — Exact Decimal Price-Time Priority Matching Engine

You are working in the `orderbook` repository (current directory): a Python
limit-order book matching engine.

## Problem & Bug Report

The current implementation in `src/orderbook/engine.py` passes basic integer
GTC smoke tests, but suffers from precision, time-in-force, and priority bugs:

1. **Binary float drift**:
   - Prices and quantities are stored and summed as IEEE-754 `float`s, breaking
     conservation invariants (`0.1 + 0.2 != 0.3`), corrupting sub-cent ticks
     (`0.00000001`), and producing quote-amount drift.
2. **Broken `FOK` and `POST_ONLY` semantics**:
   - `FOK` orders partially consume resting orders before aborting instead of
     leaving the book completely untouched when full quantity is unavailable.
   - `POST_ONLY` orders only check strict inequality (`>` / `<`) instead of
     rejecting when `price >= best_ask` (for `BUY`) or `price <= best_bid`
     (for `SELL`).
3. **Broken `replace_order` priority semantics**:
   - Downsizing an order at the same price (`new_qty <= current_qty`) loses
     its FIFO queue position instead of retaining time priority.
   - Upsizing (`new_qty > current_qty`) fails to move the order to the back of
     the queue / re-match as a cancel-replace.

Read `README.md` for the complete specification.

## What to do

1. Fix `src/orderbook/engine.py` (using Python 3.12 stdlib only) to use exact
   `Decimal` arithmetic, enforce all TIF and cancel-replace/downsize rules,
   and maintain exact zero-drift conservation.
2. Add a regression test file under `tests/` that **fails on the initial code
   and passes with your fix**, exercising the public API (`orderbook`) only.

## Constraints

- Do not modify `pyproject.toml` or `README.md`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
