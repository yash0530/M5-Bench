"""Snapshot equivalence verification and stream audit utilities."""
from __future__ import annotations

from dataclasses import dataclass

from .aggregate import AccountAggregate
from .repository import AccountRepository
from .snapshot_store import InMemorySnapshotStore
from .store import InMemoryEventStore
from .upcaster import UpcasterChain, default_upcaster_chain


@dataclass(frozen=True)
class AuditMismatch:
    stream_id: str
    detail: str


def replay_from_scratch(
    store: InMemoryEventStore,
    stream_id: str,
    upcaster: UpcasterChain | None = None,
) -> AccountAggregate:
    """Hydrate ``stream_id`` cleanly from stream version 0 with upcasting."""
    chain = upcaster if upcaster is not None else default_upcaster_chain()
    agg = AccountAggregate(stream_id=stream_id)
    for env in store.read_stream(stream_id, after_version=0):
        agg.apply(chain.upcast(env))
    return agg


def verify_snapshot_equivalence(
    store: InMemoryEventStore,
    snapshots: InMemorySnapshotStore,
    upcaster: UpcasterChain | None = None,
) -> list[AuditMismatch]:
    """Compare repository hydration against clean full-log replay across all streams."""
    chain = upcaster if upcaster is not None else default_upcaster_chain()
    repo = AccountRepository(store, snapshots, chain)
    mismatches: list[AuditMismatch] = []

    for sid in store.stream_ids():
        via_repo = repo.load(sid)
        via_replay = replay_from_scratch(store, sid, chain)
        if via_repo.version != via_replay.version or via_repo.to_state_dict() != via_replay.to_state_dict():
            mismatches.append(
                AuditMismatch(
                    stream_id=sid,
                    detail=f"repo=({via_repo.version}, {via_repo.to_state_dict()}) != replay=({via_replay.version}, {via_replay.to_state_dict()})",
                )
            )
    return mismatches
