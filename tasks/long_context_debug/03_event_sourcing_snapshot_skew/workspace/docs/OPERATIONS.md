# ChronoStore Operations & Migration Guide

## Rolling Out Aggregate Schema V3

When deploying `AccountAggregate` `SCHEMA_VERSION = 3`:
1. Ensure `default_upcaster_chain()` registers all migrations from `specs/migrations.json`.
2. Existing `v1` and `v2` snapshots remain in `SnapshotStore` until overwritten;
   `Repository.load()` must transparently bypass stale-schema snapshots and
   rebuild state from stream version `0`.
3. Asynchronous read models (`BalanceSummaryProjection`, `AuditProjection`)
   should run `catch_up()` with `batch_size >= 1` after deployment; global log
   watermarks must advance across unhandled event types without double-counting.
4. Run `chronostore.compactor.verify_snapshot_equivalence` to confirm snapshot
   hydration matches clean full-stream replay across every stream.
