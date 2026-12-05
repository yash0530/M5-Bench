"""Bounded multi-hop FX settlement path optimizer."""
from __future__ import annotations

from datetime import datetime, timezone

from .calendar import resolve_hop_dates
from .errors import InsufficientNotionalError, InvalidRouteRequestError, NoRouteFoundError
from .models import HopExecution, MarketSnapshot, QuoteEdge, RoutePlan, RouteRequest
from .pricing import price_hop
from .rounding import get_currency_spec


def _plan_sort_key(plan: RoutePlan) -> tuple[int, int, int, tuple[str, ...]]:
    return (
        -plan.dest_minor,
        plan.total_settlement_days,
        len(plan.legs),
        plan.currency_path,
    )


def find_all_valid_routes(
    request: RouteRequest,
    market: MarketSnapshot,
) -> list[RoutePlan]:
    """Enumerate all valid simple-path settlement routes satisfying liquidity and SLA."""
    if request.source_ccy == request.dest_ccy:
        raise InvalidRouteRequestError("source_ccy and dest_ccy must differ")
    if request.gross_source_minor <= 0:
        raise InvalidRouteRequestError("gross_source_minor must be positive")
    if request.max_hops < 1:
        raise InvalidRouteRequestError("max_hops must be >= 1")

    get_currency_spec(request.source_ccy, market.currencies)
    get_currency_spec(request.dest_ccy, market.currencies)

    req_date = datetime.fromtimestamp(request.exec_ts_utc, tz=timezone.utc).date()

    by_source: dict[str, list[QuoteEdge]] = {}
    for q in market.quotes:
        if q.valid_until_utc is not None and request.exec_ts_utc > q.valid_until_utc:
            continue
        by_source.setdefault(q.source_ccy, []).append(q)

    valid_plans: list[RoutePlan] = []

    def dfs(
        cur_ccy: str,
        cur_minor: int,
        cur_date,
        visited: set[str],
        path: tuple[str, ...],
        legs: tuple[HopExecution, ...],
    ) -> None:
        if cur_ccy == request.dest_ccy and legs:
            total_days = (cur_date - req_date).days
            if request.max_settlement_days is not None and total_days > request.max_settlement_days:
                return
            valid_plans.append(
                RoutePlan(
                    source_ccy=request.source_ccy,
                    dest_ccy=request.dest_ccy,
                    gross_source_minor=request.gross_source_minor,
                    dest_minor=cur_minor,
                    total_settlement_days=total_days,
                    currency_path=path,
                    legs=legs,
                )
            )
            return

        if len(legs) >= request.max_hops:
            return

        for edge in by_source.get(cur_ccy, ()):
            if edge.dest_ccy in visited:
                continue
            if edge.max_notional_minor is not None and cur_minor > edge.max_notional_minor:
                continue
            src_spec = get_currency_spec(edge.source_ccy, market.currencies)
            dst_spec = get_currency_spec(edge.dest_ccy, market.currencies)
            exec_date, settle_date = resolve_hop_dates(
                src_spec,
                dst_spec,
                market.holidays_by_rail,
                earliest_date=cur_date,
                exec_ts_utc=request.exec_ts_utc,
                settlement_lag_days=edge.settlement_lag_days,
            )
            try:
                hop = price_hop(
                    edge,
                    cur_minor,
                    market.currencies,
                    market.fee_schedule,
                    exec_date,
                    settle_date,
                )
            except InsufficientNotionalError:
                continue
            if hop.dest_minor <= 0:
                continue
            dfs(
                edge.dest_ccy,
                hop.dest_minor,
                settle_date,
                visited | {edge.dest_ccy},
                path + (edge.dest_ccy,),
                legs + (hop,),
            )

    dfs(request.source_ccy, request.gross_source_minor, req_date, {request.source_ccy}, (request.source_ccy,), ())
    return sorted(valid_plans, key=_plan_sort_key)


def find_best_route(request: RouteRequest, market: MarketSnapshot) -> RoutePlan:
    """Return the single optimal RoutePlan maximizing delivered minor units and tie-breakers."""
    plans = find_all_valid_routes(request, market)
    if not plans:
        raise NoRouteFoundError(f"no valid route from {request.source_ccy} to {request.dest_ccy}")
    return plans[0]
