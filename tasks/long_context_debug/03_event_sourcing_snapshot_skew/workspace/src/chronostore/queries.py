"""Point-in-time stream reconstruction and read-model query helpers."""
from __future__ import annotations

from dataclasses import dataclass

from .aggregate import AccountAggregate
from .projector import AccountBalanceView, BalanceSummaryProjection
from .store import InMemoryEventStore
from .upcaster import UpcasterChain, default_upcaster_chain


@dataclass(frozen=True)
class AccountStatementLine:
    stream_version: int
    global_pos: int
    event_type: str
    delta_available: int
    delta_reserved: int
    balance_after: int


def hydrate_at_version(
    store: InMemoryEventStore,
    stream_id: str,
    target_version: int,
    upcaster: UpcasterChain | None = None,
) -> AccountAggregate:
    """Reconstruct ``AccountAggregate`` state as of ``target_version``."""
    chain = upcaster if upcaster is not None else default_upcaster_chain()
    agg = AccountAggregate(stream_id=stream_id)
    for env in store.read_stream(stream_id, after_version=0):
        if env.stream_version > target_version:
            break
        agg.apply(chain.upcast(env))
    return agg


def build_account_statement(
    store: InMemoryEventStore,
    stream_id: str,
    upcaster: UpcasterChain | None = None,
) -> list[AccountStatementLine]:
    """Produce a per-event balance statement over ``stream_id``."""
    chain = upcaster if upcaster is not None else default_upcaster_chain()
    agg = AccountAggregate(stream_id=stream_id)
    lines: list[AccountStatementLine] = []
    for raw in store.read_stream(stream_id, after_version=0):
        prev_avail = agg.available_cents
        prev_res = agg.reserved_cents
        up = chain.upcast(raw)
        agg.apply(up)
        lines.append(
            AccountStatementLine(
                stream_version=up.stream_version,
                global_pos=up.global_pos,
                event_type=up.event_type,
                delta_available=agg.available_cents - prev_avail,
                delta_reserved=agg.reserved_cents - prev_res,
                balance_after=agg.available_cents,
            )
        )
    return lines


def query_views_by_currency(
    projection: BalanceSummaryProjection,
    currency: str,
    *,
    min_available_cents: int = 0,
) -> list[AccountBalanceView]:
    """Return sorted AccountBalanceView entries matching ``currency`` and minimum balance."""
    return [
        view
        for _, view in sorted(projection.views.items())
        if view.currency == currency and view.available_cents >= min_available_cents
    ]
