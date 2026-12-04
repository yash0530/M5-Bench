"""Stream retention, snapshot-backed archival, and compaction eligibility checks."""
from __future__ import annotations

from dataclasses import dataclass

from .aggregate import AccountAggregate
from .models import EventEnvelope
from .snapshot_store import InMemorySnapshotStore
from .store import InMemoryEventStore


@dataclass(frozen=True)
class CompactionPlan:
    stream_id: str
    eligible: bool
    reason: str
    archive_up_to_version: int
    retained_tail_count: int


class RetentionManager:
    """Evaluates compaction eligibility and archives pre-snapshot stream prefixes."""

    def __init__(self, store: InMemoryEventStore, snapshots: InMemorySnapshotStore) -> None:
        self.store = store
        self.snapshots = snapshots
        self._archived: dict[str, list[EventEnvelope]] = {}

    def plan_compaction(self, stream_id: str, *, min_tail_events: int = 2) -> CompactionPlan:
        events = self.store.read_stream(stream_id, after_version=0)
        snap = self.snapshots.load(stream_id)
        if snap is None:
            return CompactionPlan(stream_id, False, "no snapshot available", 0, len(events))
        if snap.schema_version != AccountAggregate.SCHEMA_VERSION:
            return CompactionPlan(
                stream_id,
                False,
                f"stale snapshot schema v{snap.schema_version} != v{AccountAggregate.SCHEMA_VERSION}",
                0,
                len(events),
            )
        tail = [e for e in events if e.stream_version > snap.aggregate_version]
        if len(tail) < min_tail_events:
            return CompactionPlan(
                stream_id,
                False,
                f"tail length {len(tail)} < min_tail_events {min_tail_events}",
                0,
                len(tail),
            )
        return CompactionPlan(
            stream_id,
            True,
            "ready for archival",
            snap.aggregate_version,
            len(tail),
        )

    def archive_eligible(self, *, min_tail_events: int = 2) -> dict[str, CompactionPlan]:
        plans: dict[str, CompactionPlan] = {}
        for sid in self.store.stream_ids():
            plan = self.plan_compaction(sid, min_tail_events=min_tail_events)
            plans[sid] = plan
            if plan.eligible:
                prefix = [
                    e
                    for e in self.store.read_stream(sid, after_version=0)
                    if e.stream_version <= plan.archive_up_to_version
                ]
                self._archived[sid] = prefix
        return plans

    def archived_events(self, stream_id: str) -> tuple[EventEnvelope, ...]:
        return tuple(self._archived.get(stream_id, ()))
