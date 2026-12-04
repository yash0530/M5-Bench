# LedgerFlow #208 — Epoch Checkpoint Skew & Cross-Shard Reversal Reconciliation Bugs

You are working in the `ledgerflow` repository (current directory): a multi-shard
double-entry distributed settlement ledger and cross-shard reconciliation engine.

## Problem Report

Production close audits at epoch boundaries have uncovered three interacting
accounting and integrity failures when transfers arrive out of epoch order,
span multiple currencies/sides, or include cross-shard reversals across epochs:

1. **Out-of-order epoch checkpoint leakage**: When a late retry for epoch `E`
   commits on a shard *after* an entry for `epoch = E + 1` has already been
   appended, `build_checkpoint(journal, E)` and `verify_checkpoint(journal, ckpt)`
   mis-select entries by sequence prefix instead of `entry.epoch <= E`, leaking
   future-epoch entries into epoch `E`'s balances, counts, and Merkle root.
2. **Non-canonical posting sort & missing reversal identity in digests**:
   Entries containing postings on the same account with equal minor amounts in
   different currencies or sides produce order-dependent Merkle digests, and
   `is_reversal` is omitted from canonical entry digests.
3. **Epoch-unbounded / naive reversal pairing in reconciliation**:
   `reconcile_epoch(journals, checkpoints, target_epoch, ...)` scans entries
   beyond `target_epoch` and collapses all legs for a `transfer_id` by net sum
   instead of pairing original legs and reversal legs independently at `<= target_epoch`.
   As a result, an epoch `E + 1` reversal falsely cancels an epoch `E` transfer,
   and half-reversed transfers or unmatched inbound reversals are misclassified.

## Where the Spec Lives

Read the full architecture and protocol specifications before editing:
- `docs/ARCHITECTURE.md`
- `docs/PROTOCOL_SPEC.md`
- `docs/RUNBOOK.md`
- `specs/currencies.json`

## What to Do

1. Fix all root causes across `src/ledgerflow/` so canonical encoding, epoch
   checkpoints, checkpoint verification, and cross-shard epoch reconciliation
   strictly satisfy `docs/PROTOCOL_SPEC.md`.
2. Add a regression test file under `tests/` (exercising the public `ledgerflow`
   API only — do not test private helpers) that **fails on the current buggy
   repository and passes with your fix**.

## Constraints

- Do not delete, skip, or weaken any existing test; the existing suite must
  continue to pass.
- Do not modify `pyproject.toml`, `README.md`, `docs/`, or `specs/`; do not add
  `conftest.py` or scratch files.
- Only files under `src/` and `tests/` may be added or modified.
