"""Hidden ground-truth tests for ChronoStore #405 (never shipped to agent)."""
import copy
from pathlib import Path

from chronostore import (
    AccountRepository,
    BalanceSummaryProjection,
    Command,
    InMemoryEventStore,
    InMemorySnapshotStore,
    NewEvent,
    ProjectionEngine,
    default_upcaster_chain,
    verify_snapshot_equivalence,
)
from chronostore.replay_cli import load_fixture_into_store, run_migration_audit


def test_multihop_upcasting_does_not_mutate_store():
    store = InMemoryEventStore()
    store.append(
        "acc-v1",
        0,
        [
            NewEvent("AccountOpened", 1, {"initial_balance": 2000}, command_id="c1"),
            NewEvent("FundsDeposited", 1, {"amount": 500}, command_id="c2"),
            NewEvent("FundsReserved", 1, {"hold_amount": 300}, command_id="c3"),
        ],
    )
    raw_before = copy.deepcopy([e.payload for e in store.read_stream("acc-v1")])

    chain = default_upcaster_chain()
    up_open = chain.upcast(store.read_stream("acc-v1")[0])
    assert up_open.schema_version == 3
    assert up_open.payload == {
        "opening_cents": 2000,
        "currency": "USD",
        "tier": "STANDARD",
        "status": "ACTIVE",
    }

    raw_after = [e.payload for e in store.read_stream("acc-v1")]
    assert raw_after == raw_before


def test_stale_schema_snapshot_falls_back_to_full_upcasted_replay():
    store = InMemoryEventStore()
    snaps = InMemorySnapshotStore()
    store.append(
        "acc-stale",
        0,
        [
            NewEvent("AccountOpened", 1, {"initial_balance": 10_000}, command_id="cmd-open"),
            NewEvent("FundsDeposited", 1, {"amount": 2500}, command_id="cmd-dep"),
            NewEvent("FundsWithdrawn", 1, {"amount": 500}, command_id="cmd-wdr"),
        ],
    )
    # Persist a stale v1 snapshot (missing tier/status/reserved_cents and wrong schema_version)
    snaps.save(
        stream_id="acc-stale",
        aggregate_version=2,
        schema_version=1,
        state={"available_cents": 12500, "currency": "USD"},
        recent_command_ids=("cmd-open", "cmd-dep"),
    )

    repo = AccountRepository(store, snaps)
    agg = repo.load("acc-stale")
    assert agg.version == 3
    assert agg.available_cents == 12_000
    assert agg.tier == "STANDARD"
    assert agg.status == "ACTIVE"
    assert agg.has_processed("cmd-open")
    assert agg.has_processed("cmd-wdr")


def test_current_schema_snapshot_upcasts_legacy_tail_and_preserves_dedup():
    store = InMemoryEventStore()
    snaps = InMemorySnapshotStore()
    repo = AccountRepository(store, snaps, snapshot_interval=2)

    repo.execute(Command("k-open", "acc-snap", "OPEN", {"opening_cents": 5000}))
    repo.execute(Command("k-dep", "acc-snap", "DEPOSIT", {"amount_cents": 1000}))
    # Auto-snapshot triggered at version 2!
    snap = snaps.load("acc-snap")
    assert snap is not None and snap.aggregate_version == 2

    # Retry pre-snapshot command in a fresh repository instance -> MUST deduplicate!
    repo2 = AccountRepository(store, snaps, snapshot_interval=2)
    dup = repo2.execute(Command("k-dep", "acc-snap", "DEPOSIT", {"amount_cents": 1000}))
    assert dup.deduplicated is True
    assert repo2.load("acc-snap").available_cents == 6000

    # Append a legacy v1 tail event after snapshot v2 and load via repo2
    store.append("acc-snap", 2, [NewEvent("FundsDeposited", 1, {"amount": 750}, command_id="k-tail")])
    agg = repo2.load("acc-snap")
    assert agg.version == 3
    assert agg.available_cents == 6750
    assert verify_snapshot_equivalence(store, snaps) == []


def test_projection_catches_up_legacy_events_and_unhandled_gaps():
    fixture = Path(__file__).resolve().parents[1] / "specs" / "sample_legacy_stream.json"
    store = load_fixture_into_store(fixture)
    snaps = InMemorySnapshotStore()

    # Interleave extra AuditNoteAdded events so handled/unhandled alternate across batches
    store.append(
        "legacy-001",
        store.stream_version("legacy-001"),
        [
            NewEvent("AuditNoteAdded", 1, {"note": "a1"}),
            NewEvent("AuditNoteAdded", 1, {"note": "a2"}),
            NewEvent("FundsDeposited", 1, {"amount": 1000}),
        ],
    )

    proj_batched = BalanceSummaryProjection()
    eng_batched = ProjectionEngine(store, proj_batched)
    # Catch up in small batches of 2 so AuditNoteAdded splits across batches
    eng_batched.catch_up(batch_size=2)
    assert eng_batched.checkpoint.last_global_pos == store.global_head()
    # Calling catch_up again must be a strict no-op (no re-projection!)
    assert eng_batched.catch_up(batch_size=2) == 0

    proj_single = BalanceSummaryProjection()
    eng_single = ProjectionEngine(store, proj_single)
    eng_single.catch_up(batch_size=100)

    assert proj_batched.views["legacy-001"] == proj_single.views["legacy-001"]
    assert proj_batched.views["legacy-001"].available_cents == 26_000
    assert proj_batched.views["legacy-001"].reserved_cents == 3_000
    assert proj_batched.total_deposits_by_currency == {"EUR": 4500, "USD": 6000}

    audit = run_migration_audit(store, snaps)
    assert audit["ok"] is True
