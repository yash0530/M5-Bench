"""Tests for AccountRepository command execution and current-schema snapshots."""
import pytest

from chronostore import (
    AccountRepository,
    AggregateInvariantError,
    Command,
    InMemoryEventStore,
    InMemorySnapshotStore,
    SnapshotIntegrityError,
    verify_snapshot_equivalence,
)


def test_command_execution_and_auto_snapshot_same_schema():
    store = InMemoryEventStore()
    snaps = InMemorySnapshotStore()
    repo = AccountRepository(store, snaps, snapshot_interval=3)

    repo.execute(Command("c1", "acc-1", "OPEN", {"opening_cents": 1000, "currency": "USD"}))
    repo.execute(Command("c2", "acc-1", "DEPOSIT", {"amount_cents": 500}))
    repo.execute(Command("c3", "acc-1", "RESERVE", {"amount_cents": 300}))

    snap = snaps.load("acc-1")
    assert snap is not None
    assert snap.aggregate_version == 3
    assert snap.schema_version == 3

    # Additional command after snapshot, same schema
    repo.execute(Command("c4", "acc-1", "WITHDRAW", {"amount_cents": 200}))
    agg = repo.load("acc-1")
    assert agg.version == 4
    assert agg.available_cents == 1000
    assert agg.reserved_cents == 300
    assert verify_snapshot_equivalence(store, snaps) == []


def test_invariant_and_snapshot_tamper_detection():
    store = InMemoryEventStore()
    snaps = InMemorySnapshotStore()
    repo = AccountRepository(store, snaps)
    repo.execute(Command("c1", "acc-2", "OPEN", {"opening_cents": 100}))
    with pytest.raises(AggregateInvariantError):
        repo.execute(Command("c2", "acc-2", "WITHDRAW", {"amount_cents": 500}))

    rec = snaps.save(stream_id="acc-2", aggregate_version=1, schema_version=3, state={"available_cents": 100, "reserved_cents": 0, "currency": "USD", "tier": "STANDARD", "status": "ACTIVE"})
    from dataclasses import replace
    snaps.put_raw(replace(rec, state={**rec.state, "available_cents": 999999}))
    with pytest.raises(SnapshotIntegrityError):
        snaps.load("acc-2")
