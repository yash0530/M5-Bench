"""ChronoStore public API."""
from __future__ import annotations

from .aggregate import AccountAggregate
from .compactor import AuditMismatch, replay_from_scratch, verify_snapshot_equivalence
from .errors import (
    AggregateInvariantError,
    ChronoStoreError,
    ConcurrencyConflictError,
    SnapshotIntegrityError,
    UnknownEventSchemaError,
)
from .models import Command, CommandResult, EventEnvelope, NewEvent, ProjectionCheckpoint, SnapshotRecord
from .projector import AccountBalanceView, BalanceSummaryProjection, ProjectionEngine
from .repository import AccountRepository
from .snapshot_store import InMemorySnapshotStore, compute_snapshot_digest
from .store import InMemoryEventStore
from .upcaster import UpcasterChain, default_upcaster_chain

__all__ = [
    "AccountAggregate",
    "AccountBalanceView",
    "AccountRepository",
    "AggregateInvariantError",
    "AuditMismatch",
    "BalanceSummaryProjection",
    "ChronoStoreError",
    "Command",
    "CommandResult",
    "ConcurrencyConflictError",
    "EventEnvelope",
    "InMemoryEventStore",
    "InMemorySnapshotStore",
    "NewEvent",
    "ProjectionCheckpoint",
    "ProjectionEngine",
    "SnapshotIntegrityError",
    "SnapshotRecord",
    "UnknownEventSchemaError",
    "UpcasterChain",
    "compute_snapshot_digest",
    "default_upcaster_chain",
    "replay_from_scratch",
    "verify_snapshot_equivalence",
]
