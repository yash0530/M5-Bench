"""Tests for point-in-time hydration, statements, and projection queries."""
from chronostore import (
    AccountRepository,
    BalanceSummaryProjection,
    Command,
    InMemoryEventStore,
    ProjectionEngine,
)
from chronostore.queries import build_account_statement, hydrate_at_version, query_views_by_currency


def test_point_in_time_hydration_and_statement():
    store = InMemoryEventStore()
    repo = AccountRepository(store)
    repo.execute(Command("c1", "acc-q1", "OPEN", {"opening_cents": 1000, "currency": "USD"}))
    repo.execute(Command("c2", "acc-q1", "DEPOSIT", {"amount_cents": 500}))
    repo.execute(Command("c3", "acc-q1", "RESERVE", {"amount_cents": 200}))
    repo.execute(Command("c4", "acc-q1", "WITHDRAW", {"amount_cents": 300}))

    v2 = hydrate_at_version(store, "acc-q1", 2)
    assert v2.available_cents == 1500
    assert v2.reserved_cents == 0

    stmt = build_account_statement(store, "acc-q1")
    assert [line.balance_after for line in stmt] == [1000, 1500, 1300, 1000]

    proj = BalanceSummaryProjection()
    eng = ProjectionEngine(store, proj)
    eng.catch_up(batch_size=10)
    usd_views = query_views_by_currency(proj, "USD", min_available_cents=500)
    assert len(usd_views) == 1
    assert usd_views[0].stream_id == "acc-q1"
