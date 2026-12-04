# ChronoStore Stream Retention & Telemetry Policy

## Compaction & Archival Windows

`chronostore.retention.RetentionManager` enforces bounded stream retention:
- A stream may only compact events up to `cutoff_version` if a verified
  `SnapshotRecord` exists at `aggregate_version >= cutoff_version` with
  `schema_version == AccountAggregate.SCHEMA_VERSION`.
- Compaction never deletes the snapshot's `recent_command_ids` dedup window.
- Projections that lag behind an archived cutoff MUST either catch up before
  compaction or rebuild from snapshot state.

## Telemetry Counters (`chronostore.metrics`)

`StoreMetricsCollector` computes per-stream version counts, snapshot coverage
ratios, schema version distributions across stored envelopes, and projection
lag (`store.global_head() - engine.checkpoint.last_global_pos`).
