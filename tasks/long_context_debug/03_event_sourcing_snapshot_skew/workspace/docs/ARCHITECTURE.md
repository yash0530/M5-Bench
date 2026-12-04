# ChronoStore Architecture

## 1. Event Log & Position Coordinates

Every committed event receives two strictly positive monotonic coordinates:
- `stream_version`: 1-based contiguous sequence within `stream_id` (`1, 2, ...`).
- `global_pos`: 1-based contiguous sequence across the entire `InMemoryEventStore`
  (`1, 2, 3, ...`).

`EventStore.append(stream_id, expected_version, events)` validates
`expected_version == current_stream_version` atomically before assigning both
`stream_version` and `global_pos`. Concurrent writers racing on the same
`expected_version` receive `ConcurrencyConflictError`.

## 2. Aggregate State & Command Idempotency

`AccountAggregate` (current `SCHEMA_VERSION = 3`) maintains:
- `available_cents`: spendable balance (`int`)
- `reserved_cents`: held/escrowed balance (`int`)
- `currency`: ISO currency code (`str`)
- `tier`: account tier (`"STANDARD"`, `"PLUS"`, `"ENTERPRISE"`)
- `status`: `"UNINITIALIZED"`, `"ACTIVE"`, or `"FROZEN"`
- `recent_command_ids`: bounded/ordered tuple of processed `command_id` values
  used by `Repository.execute()` to make retried commands idempotent.

## 3. Module Map

```
chronostore/
  errors.py          Domain exception hierarchy
  models.py          EventEnvelope, SnapshotRecord, Command, ProjectionCheckpoint
  upcaster.py        Schema-version migration chain (UpcasterChain)
  store.py           In-memory append-only EventStore with OCC & global feed
  snapshot_store.py  Integrity-verified snapshot persistence
  aggregate.py       AccountAggregate decision & state-transition reducer
  repository.py      Hydration (snapshot + tail replay), command execution, snapshotting
  projector.py       Global-log read-model projection engine with checkpoints
  compactor.py       Snapshot equivalence audit & stream verification helpers
```
