# ChronoStore #405 — Schema Upcasting, Stale Snapshot Skew & Projection Watermark Bugs

You are working in the `chronostore` repository (current directory): an
event-sourced aggregate repository with multi-version schema upcasting,
integrity-checked snapshots, and checkpointed read-model projections.

## Problem Report

Following the rollout of `AccountAggregate` schema `v3`, streams containing
historical `v1`/`v2` events, pre-upgrade snapshots, and interleaved audit events
exhibit four interacting failures:

1. **Single-hop upcasting & in-place payload mutation**:
   `UpcasterChain.upcast()` stops after one migration hop instead of chaining
   `v1 -> v2 -> v3`, and passes stored payload dicts directly so migration
   handlers mutate `EventEnvelope.payload` inside the event store.
2. **Stale snapshot hydration & un-upcasted tail replay**:
   `AccountRepository.load()` hydrates `SnapshotRecord` entries without checking
   `snap.schema_version == AccountAggregate.SCHEMA_VERSION`, and replays tail
   events after a snapshot without passing them through `self.upcaster`.
3. **Lost command deduplication across snapshot boundaries**:
   `AccountRepository.save_snapshot()` drops `recent_command_ids`, causing
   retried commands after snapshotting to double-apply.
4. **Projection watermark skew & missing upcasting**:
   `ProjectionEngine.catch_up()` skips upcasting on global feed events and
   advances `checkpoint.last_global_pos` by `handled_in_batch` instead of
   `batch[-1].global_pos`, causing duplicate re-projection whenever unhandled
   events (e.g. `AuditNoteAdded`) appear in the log.

## Where the Spec Lives

Read the architecture and contract documents before editing:
- `docs/ARCHITECTURE.md`
- `docs/UPCAST_AND_SNAPSHOTS.md`
- `docs/SAGA_AND_RECOVERY.md`
- `docs/RETENTION_POLICY.md`
- `specs/migrations.json`

## What to Do

1. Fix all root causes across `src/chronostore/` so `upcaster`, `repository`,
   and `projector` strictly obey `docs/UPCAST_AND_SNAPSHOTS.md`.
2. Add a regression test file under `tests/` (exercising the public `chronostore`
   API only) that **fails on the current buggy repository and passes with your fix**.

## Constraints

- Do not delete, skip, or weaken any existing test; the existing suite must
  continue to pass.
- Do not modify `pyproject.toml`, `README.md`, `docs/`, or `specs/`; do not add
  `conftest.py` or scratch files.
- Only files under `src/` and `tests/` may be added or modified.
