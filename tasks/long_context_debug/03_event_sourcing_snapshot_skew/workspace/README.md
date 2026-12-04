# ChronoStore — Event-Sourced Aggregate & Projection Engine

`chronostore` is an offline event-sourcing storage and projection framework
supporting optimistic concurrency control, multi-version event upcasting,
integrity-checked aggregate snapshots, and checkpointed read models.

## Architecture

1. **Append-Only Event Store (`chronostore.store`)**:
   Stores immutable `EventEnvelope` records ordered per-stream (`stream_version`)
   and globally (`global_pos = 1, 2, ...`) with strict `expected_version` OCC.

2. **Schema Upcaster Chain (`chronostore.upcaster`)**:
   Migrates historical event payloads (`v1 -> v2 -> v3`) to the current
   aggregate schema on read without mutating persisted envelopes.

3. **Snapshot Store & Repository (`chronostore.snapshot_store`, `chronostore.repository`)**:
   Hydrates aggregates from integrity-verified snapshots plus tail replay,
   enforces `SCHEMA_VERSION` compatibility, and deduplicates retried commands.

4. **Read-Model Projector & Compactor (`chronostore.projector`, `chronostore.compactor`)**:
   Drives batched catch-up over the global log with persisted checkpoints and
   verifies snapshot equivalence against full-log replay.

## Running Tests

```bash
pytest -q
```

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- [docs/UPCAST_AND_SNAPSHOTS.md](docs/UPCAST_AND_SNAPSHOTS.md)
- [specs/migrations.json](specs/migrations.json)
