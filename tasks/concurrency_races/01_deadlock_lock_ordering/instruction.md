# escrow — Concurrent Multi-Account Escrow & Batch Transfer Engine

You are working in the `escrow` repository (current directory): a thread-safe
in-memory multi-account ledger supporting deposits, point-to-point transfers,
atomic multi-leg batch transfers, and escrow holds/releases/refunds.

## Problem & Bug Report

The current implementation in `src/escrow/ledger.py` passes single-threaded
smoke tests, but breaks under multi-threaded contention:

1. **AB-BA deadlock**:
   - `transfer()` and `batch_transfer()` acquire per-account locks in caller
     argument / leg order (and can attempt to re-acquire the same lock across
     multiple legs touching one account), deadlocking under concurrent
     bidirectional transfers (`A -> B` vs `B -> A`) or overlapping batches.
2. **Lost-update race**:
   - `deposit()` and balance updates perform unlocked read-modify-write steps,
     dropping concurrent credits/debits under heavy contention.
3. **Partial commit & non-atomic `batch_transfer()` / escrow races**:
   - `batch_transfer()` mutates accounts leg-by-leg without atomic rollback when
     a later leg fails (e.g. insufficient funds or unknown account), leaving
     partial transfers committed and visible to concurrent readers.
   - Concurrent `release_escrow()` and `refund_escrow()` on the same `hold_id`
     race and can both succeed, violating balance conservation.
   - `total_system_balance()` reads account balances without a consistent
     multi-account lock snapshot, observing torn totals mid-transfer.

Read `README.md` for the full API and concurrency specification.

## What to do

1. Fix `src/escrow/ledger.py` (using Python 3.12 stdlib only) using a strict
   deterministic lock hierarchy (sorted account IDs), atomic rollback for
   `batch_transfer()`, consistent multi-account snapshots, and race-free escrow
   state transitions.
2. Add a regression test file under `tests/` that **fails on the initial code
   and passes with your fix**, exercising the public API (`escrow`) only. Use
   bounded thread join timeouts so deadlocks fail fast instead of hanging.

## Constraints

- Do not modify `pyproject.toml` or `README.md`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
