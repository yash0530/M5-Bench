"""Immutable domain records for ChronoStore."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class EventEnvelope:
    stream_id: str
    stream_version: int
    global_pos: int
    event_type: str
    schema_version: int
    payload: dict[str, Any]
    command_id: str = ""
    metadata: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class NewEvent:
    event_type: str
    schema_version: int
    payload: dict[str, Any]
    command_id: str = ""
    metadata: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class SnapshotRecord:
    stream_id: str
    aggregate_version: int
    schema_version: int
    state: dict[str, Any]
    recent_command_ids: tuple[str, ...]
    state_digest: str


@dataclass(frozen=True)
class Command:
    command_id: str
    stream_id: str
    kind: str  # "OPEN", "DEPOSIT", "WITHDRAW", "RESERVE", "RELEASE", "FREEZE", "NOTE"
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CommandResult:
    stream_id: str
    new_version: int
    deduplicated: bool
    emitted_events: tuple[EventEnvelope, ...]


@dataclass
class ProjectionCheckpoint:
    projection_name: str
    last_global_pos: int = 0
    processed_count: int = 0
