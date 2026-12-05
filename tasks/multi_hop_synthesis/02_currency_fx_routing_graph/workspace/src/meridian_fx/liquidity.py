"""Nostro/Vostro liquidity tracking and settlement schedule aggregation.

Protected treasury operations module: relies on accurate HopExecution dates
and minor-unit amounts produced by pricing, calendar, and router modules.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from .models import MarketSnapshot, RoutePlan
from .rounding import to_major


@dataclass
class NostroLedger:
    """Tracks per-currency Nostro account balances and daily net settlements."""

    balances_minor: dict[str, int] = field(default_factory=dict)

    def can_fund(self, ccy: str, amount_minor: int) -> bool:
        return self.balances_minor.get(ccy, 0) >= amount_minor

    def apply_plan(self, plan: RoutePlan) -> None:
        """Apply net source debit and destination credit to Nostro accounts."""
        src = plan.source_ccy
        dst = plan.dest_ccy
        if not self.can_fund(src, plan.gross_source_minor):
            raise ValueError(
                f"insufficient {src} Nostro balance: have {self.balances_minor.get(src, 0)}, need {plan.gross_source_minor}"
            )
        self.balances_minor[src] = self.balances_minor.get(src, 0) - plan.gross_source_minor
        self.balances_minor[dst] = self.balances_minor.get(dst, 0) + plan.dest_minor


@dataclass(frozen=True)
class DailySettlementBucket:
    settlement_date: date
    clearing_rail: str
    currency: str
    net_flow_minor: int
    net_flow_major: Decimal


def aggregate_settlement_schedule(
    plans: list[RoutePlan],
    market: MarketSnapshot,
) -> list[DailySettlementBucket]:
    """Aggregate net inflows and outflows per (settlement_date, rail, currency)."""
    totals: dict[tuple[date, str, str], int] = {}
    for plan in plans:
        for leg in plan.legs:
            src_rail = market.currencies[leg.source_ccy].clearing_rail
            dst_rail = market.currencies[leg.dest_ccy].clearing_rail
            k_out = (leg.settlement_date, src_rail, leg.source_ccy)
            k_in = (leg.settlement_date, dst_rail, leg.dest_ccy)
            totals[k_out] = totals.get(k_out, 0) - leg.gross_source_minor
            totals[k_in] = totals.get(k_in, 0) + leg.dest_minor

    buckets: list[DailySettlementBucket] = []
    for (sdate, rail, ccy), net_minor in sorted(totals.items()):
        buckets.append(
            DailySettlementBucket(
                settlement_date=sdate,
                clearing_rail=rail,
                currency=ccy,
                net_flow_minor=net_minor,
                net_flow_major=to_major(net_minor, ccy, market.currencies),
            )
        )
    return buckets


def validate_quote_graph_reachability(
    market: MarketSnapshot,
    source_ccy: str,
    dest_ccy: str,
) -> list[tuple[str, ...]]:
    """Return all simple currency paths from source_ccy to dest_ccy up to length 4."""
    adj: dict[str, list[str]] = {}
    for q in market.quotes:
        adj.setdefault(q.source_ccy, []).append(q.dest_ccy)
    paths: list[tuple[str, ...]] = []

    def walk(cur: str, path: tuple[str, ...], seen: set[str]) -> None:
        if cur == dest_ccy and len(path) > 1:
            paths.append(path)
            return
        if len(path) >= 4:
            return
        for nxt in sorted(set(adj.get(cur, ()))) :
            if nxt not in seen:
                walk(nxt, path + (nxt,), seen | {nxt})

    walk(source_ccy, (source_ccy,), {source_ccy})
    return sorted(paths)


def summarize_rail_exposure_usd(
    plans: list[RoutePlan],
    market: MarketSnapshot,
) -> dict[str, Decimal]:
    """Compute gross USD-equivalent volume routed per clearing rail."""
    exposure: dict[str, Decimal] = {}
    for plan in plans:
        for leg in plan.legs:
            src_spec = market.currencies[leg.source_ccy]
            dst_spec = market.currencies[leg.dest_ccy]
            usd_val = to_major(leg.gross_source_minor, leg.source_ccy, market.currencies) * src_spec.usd_per_unit
            exposure[src_spec.clearing_rail] = exposure.get(src_spec.clearing_rail, Decimal("0")) + usd_val
            exposure[dst_spec.clearing_rail] = exposure.get(dst_spec.clearing_rail, Decimal("0")) + usd_val
    return {k: v.quantize(Decimal("0.01")) for k, v in sorted(exposure.items())}
