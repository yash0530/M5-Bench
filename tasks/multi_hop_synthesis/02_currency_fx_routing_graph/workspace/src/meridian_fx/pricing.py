"""Tiered FX spread selection, corridor fee deduction, and single-hop pricing."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from .errors import InsufficientNotionalError
from .models import (
    CurrencySpec,
    FeeRule,
    FeeSchedule,
    HopExecution,
    QuoteEdge,
    SpreadTier,
)
from .rounding import get_currency_spec, round_minor_decimal, to_major, to_minor_half_even


def select_spread_tier(notional_usd: Decimal, tiers: tuple[SpreadTier, ...]) -> SpreadTier:
    """Select the SpreadTier matching notional_usd (lower-bound inclusive, upper-bound exclusive)."""
    for tier in tiers:
        # BUG: strict `>` on min_usd misses exact tier boundary notionals like $100,000.
        above_min = notional_usd > tier.min_usd
        below_max = tier.max_usd is None or notional_usd < tier.max_usd
        if above_min and below_max:
            return tier
    return tiers[0]


def compute_source_fee(gross_source_minor: int, rule: FeeRule) -> int:
    """Compute source-currency corridor fee in integer minor units."""
    pct_fee = Decimal(gross_source_minor) * rule.fee_bps / Decimal("10000")
    raw_fee = round_minor_decimal(Decimal(rule.fixed_fee_minor) + pct_fee)
    # BUG: applies min_fee_minor floor but forgets max_fee_minor cap!
    return max(raw_fee, rule.min_fee_minor)


def effective_quote_rate(edge: QuoteEdge, spread_bps: Decimal) -> Decimal:
    """Compute effective customer rate (dest_major per source_major) after spread."""
    s = spread_bps / Decimal("10000")
    if not edge.is_inverted:
        return edge.mid_rate * (Decimal("1") - s)
    # BUG: applies spread after inverting ((1/mid)*(1-s)) instead of 1/(mid*(1+s)).
    return (Decimal("1") / edge.mid_rate) * (Decimal("1") - s)


def price_hop(
    edge: QuoteEdge,
    gross_source_minor: int,
    currencies: dict[str, CurrencySpec],
    fee_schedule: FeeSchedule,
    exec_date: date,
    settlement_date: date,
) -> HopExecution:
    """Price a single FX conversion hop with source fees, tiered spreads, and per-hop rounding."""
    src_spec = get_currency_spec(edge.source_ccy, currencies)
    get_currency_spec(edge.dest_ccy, currencies)

    corridor_key = f"{edge.source_ccy}->{edge.dest_ccy}"
    fee_rule = fee_schedule.corridor_fees.get(corridor_key, fee_schedule.default_fee_rule)

    notional_usd = to_major(gross_source_minor, edge.source_ccy, currencies) * src_spec.usd_per_unit
    tier = select_spread_tier(notional_usd, fee_schedule.spread_tiers)
    eff_rate = effective_quote_rate(edge, tier.spread_bps)

    fee_minor = compute_source_fee(gross_source_minor, fee_rule)
    net_source_minor = gross_source_minor - fee_minor
    if net_source_minor <= 0:
        raise InsufficientNotionalError(
            f"corridor {corridor_key} fee {fee_minor} consumes gross {gross_source_minor}"
        )

    net_source_major = to_major(net_source_minor, edge.source_ccy, currencies)
    dest_major = net_source_major * eff_rate
    dest_minor = to_minor_half_even(dest_major, edge.dest_ccy, currencies)

    return HopExecution(
        quote_id=edge.quote_id,
        source_ccy=edge.source_ccy,
        dest_ccy=edge.dest_ccy,
        gross_source_minor=gross_source_minor,
        fee_minor=fee_minor,
        net_source_minor=net_source_minor,
        dest_minor=dest_minor,
        tier_name=tier.name,
        applied_spread_bps=tier.spread_bps,
        effective_rate=eff_rate,
        exec_date=exec_date,
        settlement_date=settlement_date,
    )
