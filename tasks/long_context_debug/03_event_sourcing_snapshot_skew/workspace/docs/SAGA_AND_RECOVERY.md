# ChronoStore Transfer Saga & Recovery Specification

## 1. Cross-Account Transfer Saga (`chronostore.saga`)

Because each `AccountAggregate` owns an independent event stream (`acc-src`,
`acc-dst`), transferring funds between two accounts cannot mutate both streams
under one lock. `TransferSagaCoordinator` executes a 4-step deterministic saga:

1. **Reserve on Source**: Issue `RESERVE` (`cmd_id = f"saga:{tx_id}:reserve"`)
   on `source_stream`. If insufficient funds or frozen, abort cleanly with no
   side effects.
2. **Credit Destination**: Issue `DEPOSIT` (`cmd_id = f"saga:{tx_id}:deposit"`)
   on `dest_stream`.
   - If destination fails (e.g., `FROZEN` or `UNINITIALIZED`), issue a
     compensating `RELEASE` (`cmd_id = f"saga:{tx_id}:compensate"`) on
     `source_stream` and mark the transfer `COMPENSATED`.
3. **Settle Source**: Once destination credit succeeds, finalize the source debit
   by releasing the temporary reservation and withdrawing (or recording settlement).
4. **Audit Annotation**: Emit `NOTE` (`AuditNoteAdded`) on both streams with
   `transfer_id` so compliance projectors track cross-account movement.

Notice that `AuditNoteAdded` events are intentionally ignored by
`BalanceSummaryProjection` while being indexed by `AuditTrailProjection` —
meaning the global event log routinely interleaves financial events with
unhandled metadata events.

## 2. Offline Fixture Import & Migration Verification (`chronostore.replay_cli`)

Historical streams exported prior to schema `v3` contain `AccountOpened (v1/v2)`
and `FundsDeposited/Withdrawn/Reserved (v1)` envelopes alongside `v1`/`v2`
`SnapshotRecord` artifacts. `run_migration_audit()` loads exported fixtures,
verifies store contiguity, runs `verify_snapshot_equivalence()`, and checks that
every projection produces identical balances whether catching up in batches of
size `1` or in a single full pass.
