"""Happy-path tests for ProjectionEngine with current-schema handled events."""
from chronostore import (
    AccountRepository,
    BalanceSummaryProjection,
    Command,
    InMemoryEventStore,
    ProjectionEngine,
)


def test_projection_catches_up_current_schema_handled_events():
    store = InMemoryEventStore()
    repo = AccountRepository(store)
    repo.execute(Command("c1", "acc-1", "OPEN", {"opening_cents": 500, "currency": "USD"}))
    repo.execute(Command("c2", "acc-1", "DEPOSIT", {"amount_cents": 250}))
    repo.execute(Command("c3", "acc-1", "RESERVE", {"amount_cents": 100}))
    repo.execute(Command("c4", "acc-1", "RELEASE", {"amount_cents": 50}))

    proj = BalanceSummaryProjection()
    engine = ProjectionEngine(store, proj)
    processed = engine.catch_up(batch_size=2)
    assert processed == 4
    assert engine.checkpoint.last_global_pos == 4
    assert proj.views["acc-1"].available_cents == 700
    assert proj.views["acc-1"].reserved_cents == 50
    assert proj.total_deposits_by_currency == {"USD": 250}
    assert engine.catch_up(batch_size=2) == 0
