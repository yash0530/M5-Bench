"""Route cost attribution and effective FX slippage analytics.

Protected reporting module: downstream treasury dashboards rely on
analyze_route_slippage() without modifications.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .models import MarketSnapshot, RoutePlan
from .rounding import to_major


@dataclass(frozen=True)
class RouteAttribution:
    source_ccy: str
    dest_ccy: str
    gross_source_major: Decimal
    delivered_dest_major: Decimal
    total_fee_usd_equiv: Decimal
    weighted_spread_bps: Decimal
    hop_count: int
    total_settlement_days: int
    currency_path: tuple[str, ...]


def analyze_route_slippage(plan: RoutePlan, market: MarketSnapshot) -> RouteAttribution:
    """Decompose total fee cost (in USD equivalent) and average applied spread across hops."""
    gross_major = to_major(plan.gross_source_minor, plan.source_ccy, market.currencies)
    dest_major = to_major(plan.dest_minor, plan.dest_ccy, market.currencies)

    total_fee_usd = Decimal("0")
    total_notional_usd = Decimal("0")
    weighted_bps_sum = Decimal("0")

    for leg in plan.legs:
        src_spec = market.currencies[leg.source_ccy]
        fee_major = to_major(leg.fee_minor, leg.source_ccy, market.currencies)
        leg_gross_major = to_major(leg.gross_source_minor, leg.source_ccy, market.currencies)
        leg_usd = leg_gross_major * src_spec.usd_per_unit
        total_fee_usd += fee_major * src_spec.usd_per_unit
        total_notional_usd += leg_usd
        weighted_bps_sum += leg.applied_spread_bps * leg_usd

    avg_bps = (weighted_bps_sum / total_notional_usd) if total_notional_usd > 0 else Decimal("0")
    return RouteAttribution(
        source_ccy=plan.source_ccy,
        dest_ccy=plan.dest_ccy,
        gross_source_major=gross_major,
        delivered_dest_major=dest_major,
        total_fee_usd_equiv=total_fee_usd.quantize(Decimal("0.01")),
        weighted_spread_bps=avg_bps.quantize(Decimal("0.0001")),
        hop_count=len(plan.legs),
        total_settlement_days=plan.total_settlement_days,
        currency_path=plan.currency_path,
    )
