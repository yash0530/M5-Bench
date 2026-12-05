# actorsys — Bounded Async Partitioned Actor Dispatcher

You are working in the `actorsys` repository (current directory): a bounded
`asyncio` partitioned actor dispatcher with per-key FIFO ordering, producer
backpressure, and graceful shutdown/drain.

## Problem & Bug Report

The current implementation in `src/actorsys/dispatcher.py` passes basic smoke
tests, but fails under concurrent load, full mailboxes, and shutdown:

1. **Out-of-order per-key execution**:
   - Messages are dispatched through a shared queue with competing workers
     instead of per-partition sequential FIFO mailboxes, allowing later messages
     for the same key to overtake earlier in-flight messages.
2. **Dropped shutdown messages & drain deadlock**:
   - `drain()` attempts `put_nowait(_STOP)` into bounded queues; when a mailbox
     is full, shutdown sentinels are dropped (`asyncio.QueueFull`) and `drain()`
     deadlocks forever.
   - Producers blocked in `submit()` on a full mailbox are not woken with
     `DispatcherClosedError` when `drain()` begins, causing deadlock.
   - Handler exceptions crash worker tasks instead of failing only the
     corresponding message future, wedging `drain()` and remaining queued work.
3. **Broken backpressure / state transitions**:
   - `submit()` must suspend cleanly when the target partition mailbox reaches
     `mailbox_size` and resume as soon as the partition worker frees a slot.

Read `README.md` for the full API and concurrency specification.

## What to do

1. Fix `src/actorsys/dispatcher.py` (using Python 3.12 stdlib only) with
   deterministic per-partition FIFO mailboxes, bounded-mailbox backpressure,
   exception-safe workers, and deadlock-free graceful `drain()`.
2. Add a regression test file under `tests/` that **fails on the initial code
   and passes with your fix**, exercising the public API (`actorsys`) only
   using deterministic `asyncio.Event` gates and `asyncio.wait_for` timeouts so
   deadlocks fail fast instead of hanging.

## Constraints

- Do not modify `pyproject.toml` or `README.md`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
