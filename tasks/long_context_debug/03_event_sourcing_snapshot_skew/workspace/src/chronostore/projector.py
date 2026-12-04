"""Read-model projection engine over the global event log."""
from __future__ import annotations

from dataclasses import dataclass

from .models import EventEnvelope, ProjectionCheckpoint
from .store import InMemoryEventStore
from .upcaster import UpcasterChain, default_upcaster_chain


@dataclass
class AccountBalanceView:
    stream_id: str
    available_cents: int
    reserved_cents: int
    currency: str
    tier: str
    status: str


class BalanceSummaryProjection:
    """Materialized balance view tracking account balances across all streams."""

    HANDLED_TYPES = frozenset(
        {
            "AccountOpened",
            "FundsDeposited",
            "FundsWithdrawn",
            "FundsReserved",
            "FundsReleased",
            "AccountFrozen",
        }
    )

    def __init__(self) -> None:
        self.views: dict[str, AccountBalanceView] = {}
        self.total_deposits_by_currency: dict[str, int] = {}

    def handles(self, event_type: str) -> bool:
        return event_type in self.HANDLED_TYPES

    def apply(self, env: EventEnvelope) -> None:
        p = env.payload
        sid = env.stream_id
        et = env.event_type

        if et == "AccountOpened":
            self.views[sid] = AccountBalanceView(
                stream_id=sid,
                available_cents=int(p["opening_cents"]),
                reserved_cents=0,
                currency=str(p["currency"]),
                tier=str(p["tier"]),
                status=str(p["status"]),
            )
        elif et == "FundsDeposited":
            v = self.views[sid]
            amt = int(p["amount_cents"])
            v.available_cents += amt
            self.total_deposits_by_currency[v.currency] = (
                self.total_deposits_by_currency.get(v.currency, 0) + amt
            )
        elif et == "FundsWithdrawn":
            v = self.views[sid]
            v.available_cents -= int(p["amount_cents"])
        elif et == "FundsReserved":
            v = self.views[sid]
            amt = int(p["amount_cents"])
            v.available_cents -= amt
            v.reserved_cents += amt
        elif et == "FundsReleased":
            v = self.views[sid]
            amt = int(p["amount_cents"])
            v.reserved_cents -= amt
            v.available_cents += amt
        elif et == "AccountFrozen":
            self.views[sid].status = "FROZEN"


class ProjectionEngine:
    """Drives batched catch-up for a projection with checkpoint tracking."""

    def __init__(
        self,
        store: InMemoryEventStore,
        projection: BalanceSummaryProjection,
        upcaster: UpcasterChain | None = None,
        *,
        name: str = "balance_summary",
    ) -> None:
        self.store = store
        self.projection = projection
        self.upcaster = upcaster if upcaster is not None else default_upcaster_chain()
        self.checkpoint = ProjectionCheckpoint(projection_name=name)

    def catch_up(self, *, batch_size: int = 50) -> int:
        """Consume all new global events in batches; return number of handled events."""
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        total_handled = 0

        while True:
            batch = self.store.read_global(after_pos=self.checkpoint.last_global_pos, limit=batch_size)
            if not batch:
                break
            handled_in_batch = 0
            for raw_env in batch:
                # BUG 1: Does not upcast raw_env via self.upcaster before applying!
                if self.projection.handles(raw_env.event_type):
                    self.projection.apply(raw_env)
                    handled_in_batch += 1
                    total_handled += 1
            # BUG 2: Advances last_global_pos by handled_in_batch instead of batch[-1].global_pos,
            # causing re-projection of prior events whenever unhandled events exist in batch!
            self.checkpoint.last_global_pos += handled_in_batch
            self.checkpoint.processed_count += handled_in_batch
            if len(batch) < batch_size:
                break

        return total_handled
