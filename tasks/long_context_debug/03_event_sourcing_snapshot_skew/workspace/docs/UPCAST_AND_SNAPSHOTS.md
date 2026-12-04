# ChronoStore Upcasting, Snapshot & Projection Contracts

This document defines the normative invariants across `upcaster.py`,
`snapshot_store.py`, `repository.py`, and `projector.py`.

## 1. Multi-Hop Event Upcasting (`upcaster.py`)

`UpcasterChain.upcast(envelope)` MUST:
1. **Chain Multi-Hop Migrations**:
   If `AccountOpened` is stored at `schema_version = 1` and migrations exist for
   `1 -> 2` and `2 -> 3`, calling `upcast(envelope)` MUST apply `1 -> 2` followed
   by `2 -> 3`, returning an `EventEnvelope` with `schema_version = 3`. Stopping
   after a single hop leaves legacy `v1` events unreadable by `v3` reducers.
2. **Preserve Immutability of Stored Envelopes**:
   `upcast()` MUST deep-copy/create a fresh payload dictionary when transforming
   an envelope. Mutating `envelope.payload` in-place corrupts the persisted
   event log and breaks payload digests on subsequent reads.

## 2. Snapshot Hydration & Schema Skew (`repository.py`, `snapshot_store.py`)

Snapshots accelerate hydration by caching `state` at `aggregate_version = S`.
However, snapshots are bound to the aggregate `SCHEMA_VERSION` active when they
were written:

1. **Snapshot Schema Version Check**:
   `Repository.load(stream_id)` MUST verify `snap.schema_version == agg_cls.SCHEMA_VERSION`
   (after `SnapshotStore.load()` verifies the SHA-256 `state_digest`).
   If `snap.schema_version != agg_cls.SCHEMA_VERSION`, the snapshot is **stale**
   across a schema upgrade and MUST be ignored for hydration — the repository
   MUST fall back to full replay from `after_version=0` through `upcaster`.
2. **Tail Event Upcasting After Valid Snapshot**:
   When a snapshot's `schema_version` matches `agg_cls.SCHEMA_VERSION`, any
   tail events in `(snap.aggregate_version .. head]` MAY still have been written
   at older event schema versions (or registered upcast targets). `Repository.load()`
   MUST pass every replayed tail event through `upcaster.upcast(env)` before
   calling `aggregate.apply(env)`.
3. **Command Deduplication Window Across Snapshots**:
   `SnapshotRecord.recent_command_ids` MUST persist the aggregate's processed
   `command_id` history when saving a snapshot, and `Repository.load()` MUST
   restore `recent_command_ids` into the hydrated aggregate. Dropping
   `recent_command_ids` during snapshot save causes retried commands executed
   before the snapshot to double-apply after hydration.

## 3. Global Log Projection Watermarks (`projector.py`)

`ProjectionEngine.catch_up(batch_size=...)` consumes the global feed via
`store.read_global(after_pos=checkpoint.last_global_pos, limit=batch_size)`:

1. **Upcast Before Projecting**:
   Every event read from the global log MUST be passed through `upcaster.upcast(env)`
   before evaluating projection handlers so read models see canonical current-version
   payloads (`amount_cents`, `opening_cents`, `currency`, `tier`, etc.).
2. **Exact Watermark Advancement**:
   After processing a non-empty `batch` of events `[e_1, ..., e_m]` (some of
   which may be unhandled by this particular projection), `checkpoint.last_global_pos`
   MUST advance to `batch[-1].global_pos` (the `global_pos` of the last event
   examined in the batch), **NOT** `last_global_pos + len(handled_events)`.
   Advancing only by the count of handled events causes the cursor to fall
   behind whenever unhandled event types appear in the global stream, resulting
   in duplicate re-application of already-projected events on subsequent
   `catch_up()` calls!
3. **Atomic Projection Update**:
   Within each batch, `last_global_pos` MUST only advance after all events in
   the batch succeed; if a handler raises mid-batch, the projection state and
   `last_global_pos` must remain at the prior checkpoint.

## 4. Worked End-to-End Trace (v1 Stream + Stale Snapshot + Projection Gap)

Suppose stream `acc-legacy` was initialized under schema `v1` with:
1. `seq=1, global_pos=1`: `AccountOpened(v1, {"initial_balance": 10000})`
2. `seq=2, global_pos=2`: `FundsDeposited(v1, {"amount": 2500})`
3. `seq=3, global_pos=3`: `AuditNoteAdded(v1, {"note": "manual_review"})`
4. `seq=4, global_pos=4`: `FundsWithdrawn(v1, {"amount": 500})`

And suppose a legacy snapshot was persisted at `aggregate_version=2, schema_version=1`:
- **Upcasting**: `AccountOpened(v1)` chains `v1 -> v2` (`opening_cents=10000, currency="USD"`)
  and `v2 -> v3` (`tier="STANDARD", status="ACTIVE"`) on a deep copy of `payload`
  so `store.read_stream("acc-legacy")[0].payload` remains `{"initial_balance": 10000}`.
- **Snapshot Load**: `AccountRepository.load("acc-legacy")` observes
  `snap.schema_version (1) != AccountAggregate.SCHEMA_VERSION (3)`, discards the
  stale snapshot, and replays `seq=1..4` through `UpcasterChain.upcast()`, yielding
  `available_cents=12000, tier="STANDARD", status="ACTIVE"`.
- **Projection Catch-Up (`batch_size=2`)**:
  - Batch 1 reads `global_pos=[1, 2]`: both handled, `last_global_pos` becomes `2`.
  - Batch 2 reads `global_pos=[3, 4]`: `pos=3` (`AuditNoteAdded`) is unhandled,
    `pos=4` (`FundsWithdrawn(v1)`) is upcasted to `v2` and handled; `last_global_pos`
    MUST advance to `batch[-1].global_pos == 4` (not `2 + 1 = 3`!).
  - A subsequent `catch_up()` reads `after_pos=4` and processes `0` events.
