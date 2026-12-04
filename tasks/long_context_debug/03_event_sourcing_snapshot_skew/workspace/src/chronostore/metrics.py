"""Operational metrics and schema-distribution telemetry for ChronoStore."""
from __future__ import annotations

from dataclasses import dataclass

from .aggregate import AccountAggregate
from .projector import ProjectionEngine
from .snapshot_store import InMemorySnapshotStore
from .store import InMemoryEventStore


@dataclass(frozen=True)
class StoreMetrics:
    total_streams: int
    total_events: int
    snapshot_count: int
    stale_snapshot_streams: tuple[str, ...]
    schema_histogram: dict[tuple[str, int], int]
    projection_lag: int


def collect_store_metrics(
    store: InMemoryEventStore,
    snapshots: InMemorySnapshotStore,
    engine: ProjectionEngine | None = None,
) -> StoreMetrics:
    """Gather schema version distributions, snapshot health, and projection lag."""
    hist: dict[tuple[str, int], int] = {}
    all_events = store.read_global(after_pos=0)
    for ev in all_events:
        key = (ev.event_type, ev.schema_version)
        hist[key] = hist.get(key, 0) + 1

    snap_count = 0
    stale: list[str] = []
    for sid in store.stream_ids():
        rec = snapshots.load(sid)
        if rec is not None:
            snap_count += 1
            if rec.schema_version != AccountAggregate.SCHEMA_VERSION:
                stale.append(sid)

    lag = 0
    if engine is not None:
        lag = max(0, store.global_head() - engine.checkpoint.last_global_pos)

    return StoreMetrics(
        total_streams=len(store.stream_ids()),
        total_events=len(all_events),
        snapshot_count=snap_count,
        stale_snapshot_streams=tuple(stale),
        schema_histogram=dict(sorted(hist.items())),
        projection_lag=lag,
    )
