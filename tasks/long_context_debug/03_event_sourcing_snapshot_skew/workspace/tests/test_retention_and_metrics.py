"""Tests for retention planning and store telemetry metrics."""
from chronostore import (
    AccountRepository,
    BalanceSummaryProjection,
    Command,
    InMemoryEventStore,
    InMemorySnapshotStore,
    ProjectionEngine,
)
from chronostore.metrics import collect_store_metrics
from chronostore.retention import RetentionManager


def test_retention_plan_and_metrics():
    store = InMemoryEventStore()
    snaps = InMemorySnapshotStore()
    repo = AccountRepository(store, snaps, snapshot_interval=2)

    repo.execute(Command("c1", "acc-r", "OPEN", {"opening_cents": 1000}))
    repo.execute(Command("c2", "acc-r", "DEPOSIT", {"amount_cents": 500}))
    repo.execute(Command("c3", "acc-r", "DEPOSIT", {"amount_cents": 200}))
    repo.execute(Command("c4", "acc-r", "DEPOSIT", {"amount_cents": 300}))

    rm = RetentionManager(store, snaps)
    # Latest snapshot is at version 4 (tail=0), so min_tail_events=1 is ineligible
    p1 = rm.plan_compaction("acc-r", min_tail_events=1)
    assert not p1.eligible

    # With min_tail_events=0 it is eligible for archival up to v4
    res = rm.archive_eligible(min_tail_events=0)
    assert res["acc-r"].eligible
    assert len(rm.archived_events("acc-r")) == 4

    proj = BalanceSummaryProjection()
    eng = ProjectionEngine(store, proj)
    metrics_before = collect_store_metrics(store, snaps, eng)
    assert metrics_before.projection_lag == 4
    eng.catch_up(batch_size=10)
    metrics_after = collect_store_metrics(store, snaps, eng)
    assert metrics_after.projection_lag == 0
    assert metrics_after.snapshot_count == 1
    assert metrics_after.stale_snapshot_streams == ()
