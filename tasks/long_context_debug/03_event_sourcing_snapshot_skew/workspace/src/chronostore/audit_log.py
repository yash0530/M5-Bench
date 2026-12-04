"""Compliance audit trail projection and store integrity verification."""
from __future__ import annotations

from dataclasses import dataclass

from .models import EventEnvelope
from .store import InMemoryEventStore


@dataclass(frozen=True)
class AuditRecord:
    global_pos: int
    stream_id: str
    stream_version: int
    event_type: str
    note: str


class AuditTrailProjection:
    """Materializes audit notes and freeze events into a searchable log."""

    HANDLED_TYPES = frozenset({"AuditNoteAdded", "AccountFrozen"})

    def __init__(self) -> None:
        self.records: list[AuditRecord] = []

    def handles(self, event_type: str) -> bool:
        return event_type in self.HANDLED_TYPES

    def apply(self, env: EventEnvelope) -> None:
        note = ""
        if env.event_type == "AuditNoteAdded":
            note = str(env.payload.get("note", ""))
        elif env.event_type == "AccountFrozen":
            note = f"FROZEN:{env.payload.get('reason', '')}"
        self.records.append(
            AuditRecord(
                global_pos=env.global_pos,
                stream_id=env.stream_id,
                stream_version=env.stream_version,
                event_type=env.event_type,
                note=note,
            )
        )

    def for_stream(self, stream_id: str) -> list[AuditRecord]:
        return [r for r in self.records if r.stream_id == stream_id]


@dataclass(frozen=True)
class StoreIntegrityReport:
    total_streams: int
    total_events: int
    contiguous_global: bool
    contiguous_streams: bool
    issues: tuple[str, ...]


def verify_store_integrity(store: InMemoryEventStore) -> StoreIntegrityReport:
    """Verify monotonic global_pos and per-stream stream_version contiguity."""
    issues: list[str] = []
    global_events = store.read_global(after_pos=0)
    contiguous_global = True
    for idx, env in enumerate(global_events, start=1):
        if env.global_pos != idx:
            contiguous_global = False
            issues.append(f"global_pos gap/skew at index {idx}: got {env.global_pos}")

    contiguous_streams = True
    for sid in store.stream_ids():
        evs = store.read_stream(sid, after_version=0)
        for idx, env in enumerate(evs, start=1):
            if env.stream_version != idx:
                contiguous_streams = False
                issues.append(f"stream {sid!r} version skew at {idx}: got {env.stream_version}")

    return StoreIntegrityReport(
        total_streams=len(store.stream_ids()),
        total_events=len(global_events),
        contiguous_global=contiguous_global,
        contiguous_streams=contiguous_streams,
        issues=tuple(issues),
    )
