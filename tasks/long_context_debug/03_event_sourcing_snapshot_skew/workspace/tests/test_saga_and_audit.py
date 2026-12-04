"""Tests for cross-account transfer sagas, audit trails, and store verification."""
from chronostore import AccountRepository, Command, InMemoryEventStore, InMemorySnapshotStore
from chronostore.audit_log import AuditTrailProjection, verify_store_integrity
from chronostore.replay_cli import export_store_json, run_migration_audit
from chronostore.saga import TransferOutcome, TransferSagaCoordinator


def test_transfer_saga_completed_and_compensated():
    store = InMemoryEventStore()
    snaps = InMemorySnapshotStore()
    repo = AccountRepository(store, snaps, snapshot_interval=100)
    repo.execute(Command("o1", "src-1", "OPEN", {"opening_cents": 5000}))
    repo.execute(Command("o2", "dst-1", "OPEN", {"opening_cents": 1000}))
    repo.execute(Command("o3", "dst-frozen", "OPEN", {"opening_cents": 500}))
    repo.execute(Command("f1", "dst-frozen", "FREEZE", {"reason": "aml"}))

    coord = TransferSagaCoordinator(repo)
    ok_res = coord.transfer(
        transfer_id="tx-1",
        source_stream="src-1",
        dest_stream="dst-1",
        amount_cents=1500,
        include_audit_notes=False,
    )
    assert ok_res.outcome is TransferOutcome.COMPLETED
    assert repo.load("src-1").available_cents == 3500
    assert repo.load("src-1").reserved_cents == 0
    assert repo.load("dst-1").available_cents == 2500

    comp_res = coord.transfer(
        transfer_id="tx-2",
        source_stream="src-1",
        dest_stream="dst-frozen",
        amount_cents=1000,
    )
    assert comp_res.outcome is TransferOutcome.COMPENSATED
    assert repo.load("src-1").available_cents == 3500
    assert repo.load("src-1").reserved_cents == 0

    rej_res = coord.transfer(
        transfer_id="tx-3",
        source_stream="src-1",
        dest_stream="dst-1",
        amount_cents=999_999,
    )
    assert rej_res.outcome is TransferOutcome.REJECTED


def test_audit_trail_and_migration_audit():
    store = InMemoryEventStore()
    snaps = InMemorySnapshotStore()
    repo = AccountRepository(store, snaps, snapshot_interval=50)
    repo.execute(Command("o1", "acc-a", "OPEN", {"opening_cents": 1000}))
    repo.execute(Command("n1", "acc-a", "NOTE", {"note": "opened_ok"}))
    repo.execute(Command("f1", "acc-a", "FREEZE", {"reason": "review"}))

    audit_proj = AuditTrailProjection()
    for ev in store.read_global(after_pos=0):
        if audit_proj.handles(ev.event_type):
            audit_proj.apply(ev)
    assert len(audit_proj.for_stream("acc-a")) == 2

    rep = run_migration_audit(store, snaps)
    assert rep["ok"] is True
    assert verify_store_integrity(store).total_events == 3
    assert '"acc-a"' in export_store_json(store)
