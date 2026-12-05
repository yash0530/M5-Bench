#!/usr/bin/env bash
# Oracle fix for MeridianFX multi-hop treasury routing & settlement bugs.
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path

Path("src/meridian_fx/rounding.py").write_text(
    '''"""Currency minor-unit Decimal conversion and banker's half-even rounding."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_EVEN

from .errors import UnknownCurrencyError
from .models import CurrencySpec


def get_currency_spec(ccy: str, currencies: dict[str, CurrencySpec]) -> CurrencySpec:
    """Return CurrencySpec or raise UnknownCurrencyError."""
    if ccy not in currencies:
        raise UnknownCurrencyError(f"unknown currency: {ccy!r}")
    return currencies[ccy]


def to_major(minor: int, ccy: str, currencies: dict[str, CurrencySpec]) -> Decimal:
    """Convert integer minor units into major currency Decimal."""
    spec = get_currency_spec(ccy, currencies)
    return Decimal(minor) / (Decimal(10) ** spec.minor_digits)


def round_minor_decimal(amount_minor: Decimal) -> int:
    """Round a Decimal minor-unit quantity to an integer using ROUND_HALF_EVEN."""
    return int(amount_minor.quantize(Decimal("1"), rounding=ROUND_HALF_EVEN))


def to_minor_half_even(major: Decimal | str | int, ccy: str, currencies: dict[str, CurrencySpec]) -> int:
    """Convert a major-unit quantity to integer minor units using ROUND_HALF_EVEN."""
    spec = get_currency_spec(ccy, currencies)
    major_dec = major if isinstance(major, Decimal) else Decimal(str(major))
    scaled = major_dec * (Decimal(10) ** spec.minor_digits)
    return round_minor_decimal(scaled)
''',
    encoding="utf-8",
)

Path("src/meridian_fx/pricing.py").write_text(
    '''"""Tiered FX spread selection, corridor fee deduction, and single-hop pricing."""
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
        above_min = notional_usd >= tier.min_usd
        below_max = tier.max_usd is None or notional_usd < tier.max_usd
        if above_min and below_max:
            return tier
    return tiers[0]


def compute_source_fee(gross_source_minor: int, rule: FeeRule) -> int:
    """Compute source-currency corridor fee in integer minor units."""
    pct_fee = Decimal(gross_source_minor) * rule.fee_bps / Decimal("10000")
    raw_fee = round_minor_decimal(Decimal(rule.fixed_fee_minor) + pct_fee)
    fee = max(raw_fee, rule.min_fee_minor)
    if rule.max_fee_minor is not None:
        fee = min(fee, rule.max_fee_minor)
    return fee


def effective_quote_rate(edge: QuoteEdge, spread_bps: Decimal) -> Decimal:
    """Compute effective customer rate (dest_major per source_major) after spread."""
    s = spread_bps / Decimal("10000")
    if not edge.is_inverted:
        return edge.mid_rate * (Decimal("1") - s)
    return Decimal("1") / (edge.mid_rate * (Decimal("1") + s))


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
''',
    encoding="utf-8",
)

Path("src/meridian_fx/calendar.py").write_text(
    '''"""Clearing-rail holiday calendar, cutoff, and causal hop date resolution."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from .models import CurrencySpec


def parse_cutoff_utc(cutoff_hhmm: str) -> tuple[int, int]:
    """Parse an 'HH:MM' UTC cutoff string into (hour, minute)."""
    hh, mm = cutoff_hhmm.split(":", 1)
    return int(hh), int(mm)


def is_business_day(
    day: date,
    spec: CurrencySpec,
    holidays_by_rail: dict[str, frozenset[date]],
) -> bool:
    """Return True if `day` is a settlement business day for `spec`."""
    if day.isoweekday() in spec.weekend_days:
        return False
    rail_holidays = holidays_by_rail.get(spec.clearing_rail, frozenset())
    return day not in rail_holidays


def resolve_hop_dates(
    src_spec: CurrencySpec,
    dst_spec: CurrencySpec,
    holidays_by_rail: dict[str, frozenset[date]],
    *,
    earliest_date: date,
    exec_ts_utc: int,
    settlement_lag_days: int = 0,
) -> tuple[date, date]:
    """Resolve (exec_date, settlement_date) for a single FX hop."""
    dt = datetime.fromtimestamp(exec_ts_utc, tz=timezone.utc)
    ts_date = dt.date()
    ts_hhmm = (dt.hour, dt.minute)

    candidate = max(earliest_date, ts_date)
    effective_hhmm = (0, 0) if candidate > ts_date else ts_hhmm

    combined_cutoff = min(parse_cutoff_utc(src_spec.cutoff_utc), parse_cutoff_utc(dst_spec.cutoff_utc))
    while True:
        if (
            is_business_day(candidate, src_spec, holidays_by_rail)
            and is_business_day(candidate, dst_spec, holidays_by_rail)
            and effective_hhmm <= combined_cutoff
        ):
            break
        candidate += timedelta(days=1)
        effective_hhmm = (0, 0)

    exec_date = candidate
    settle = exec_date
    remaining = settlement_lag_days
    while remaining > 0:
        settle += timedelta(days=1)
        if is_business_day(settle, src_spec, holidays_by_rail) and is_business_day(
            settle, dst_spec, holidays_by_rail
        ):
            remaining -= 1

    return exec_date, settle
''',
    encoding="utf-8",
)

Path("src/meridian_fx/router.py").write_text(
    '''"""Bounded multi-hop FX settlement path optimizer."""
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
''',
    encoding="utf-8",
)
PYEOF

cat > tests/test_regression_fx_routing.py <<'PYEOF'
"""Regression tests for MeridianFX multi-hop rounding, pricing, calendar, and SLA bugs."""
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from meridian_fx import (
    QuoteEdge,
    RouteRequest,
    compute_source_fee,
    find_best_route,
    load_currencies,
    load_fee_schedule,
    load_holiday_calendars,
    load_market_snapshot,
    price_hop,
    resolve_hop_dates,
    round_minor_decimal,
    select_spread_tier,
)
from meridian_fx.loader import load_quotes

SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_half_even_tier_boundary_fee_cap_and_inverted_spread():
    currencies = load_currencies(SPECS_DIR / "currencies.json")
    schedule = load_fee_schedule(SPECS_DIR / "fee_schedules.json")

    assert round_minor_decimal(Decimal("100.5")) == 100
    assert select_spread_tier(Decimal("100000"), schedule.spread_tiers).name == "institutional"
    assert compute_source_fee(200_000_000, schedule.corridor_fees["USD->EUR"]) == 15000

    inv_q = QuoteEdge("q-inv", "JPY", "USD", Decimal("149.85"), is_inverted=True)
    hop = price_hop(inv_q, 1_500_000_000, currencies, schedule, date(2026, 6, 15), date(2026, 6, 15))
    assert hop.effective_rate == Decimal("1") / (Decimal("149.85") * Decimal("1.00005"))


def test_dual_rail_cutoff_and_liquidity_sla_routing():
    currencies = load_currencies(SPECS_DIR / "currencies.json")
    holidays = load_holiday_calendars(SPECS_DIR / "holiday_calendars.json")

    ts_exact = int(datetime(2026, 6, 15, 16, 30, tzinfo=timezone.utc).timestamp())
    e_d, s_d = resolve_hop_dates(
        currencies["USD"], currencies["EUR"], holidays, earliest_date=date(2026, 6, 15), exec_ts_utc=ts_exact
    )
    assert e_d == date(2026, 6, 15) and s_d == date(2026, 6, 15)

    quotes = load_quotes(SPECS_DIR / "corridor_reference_quotes.json")
    market = load_market_snapshot(SPECS_DIR, quotes=quotes)
    ts_early = int(datetime(2026, 6, 15, 5, 0, tzinfo=timezone.utc).timestamp())
    plan = find_best_route(RouteRequest("USD", "JPY", 250_000_000, ts_early, max_hops=3, max_settlement_days=0), market)
    assert plan.currency_path == ("USD", "EUR", "JPY")
    assert plan.total_settlement_days == 0
PYEOF
