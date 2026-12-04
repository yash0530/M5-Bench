"""Tests for InMemoryEventStore optimistic concurrency and global feed."""
import pytest

from chronostore import ConcurrencyConflictError, InMemoryEventStore, NewEvent


def test_append_and_occ_conflict():
    store = InMemoryEventStore()
    c1 = store.append(
        "acc-1",
        0,
        [
            NewEvent("AccountOpened", 3, {"opening_cents": 100, "currency": "USD", "tier": "STANDARD", "status": "ACTIVE"}),
            NewEvent("FundsDeposited", 2, {"amount_cents": 250}),
        ],
    )
    assert [e.stream_version for e in c1] == [1, 2]
    assert [e.global_pos for e in c1] == [1, 2]
    assert store.stream_version("acc-1") == 2

    with pytest.raises(ConcurrencyConflictError):
        store.append("acc-1", 1, [NewEvent("FundsDeposited", 2, {"amount_cents": 50})])


def test_read_stream_and_read_global():
    store = InMemoryEventStore()
    store.append("a", 0, [NewEvent("AuditNoteAdded", 1, {"note": "1"}), NewEvent("AuditNoteAdded", 1, {"note": "2"})])
    store.append("b", 0, [NewEvent("AuditNoteAdded", 1, {"note": "3"})])

    assert [e.stream_version for e in store.read_stream("a", after_version=1)] == [2]
    assert [e.global_pos for e in store.read_global(after_pos=1, limit=2)] == [2, 3]
