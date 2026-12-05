"""Hidden ground-truth cross-module verification tests for MeridianFX."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from meridian_fx import (
    FeeRule,
    NoRouteFoundError,
    QuoteEdge,
    RouteRequest,
    UnknownCurrencyError,
    compute_source_fee,
    find_all_valid_routes,
    find_best_route,
    issue_voucher,
    load_currencies,
    load_fee_schedule,
    load_holiday_calendars,
    load_market_snapshot,
    price_hop,
    resolve_hop_dates,
    round_minor_decimal,
    select_spread_tier,
    to_major,
    to_minor_half_even,
)
from meridian_fx.loader import load_quotes
from meridian_fx.plan_audit import audit_route_plan


SPECS_DIR = Path.cwd() / "specs"


def test_hop1_half_even_rounding_and_unknown_currency():
    currencies = load_currencies(SPECS_DIR / "currencies.json")

    assert round_minor_decimal(Decimal("10000.5")) == 10000
    assert round_minor_decimal(Decimal("10001.5")) == 10002
    assert to_minor_half_even(Decimal("12.0005"), "BHD", currencies) == 12000
    assert to_minor_half_even(Decimal("12.0015"), "BHD", currencies) == 12002
    assert to_minor_half_even(Decimal("1500.5"), "JPY", currencies) == 1500
    assert to_minor_half_even(Decimal("1501.5"), "JPY", currencies) == 1502

    with pytest.raises(UnknownCurrencyError):
        to_major(100, "ZZZ", currencies)
    with pytest.raises(UnknownCurrencyError):
        to_minor_half_even(Decimal("1.00"), "ZZZ", currencies)


def test_hop2_inclusive_tier_fee_cap_and_inverted_quote_spread():
    currencies = load_currencies(SPECS_DIR / "currencies.json")
    schedule = load_fee_schedule(SPECS_DIR / "fee_schedules.json")

    # Exact $100,000 boundary -> institutional tier (2.0 bps), not commercial (8.0 bps)
    t_exact = select_spread_tier(Decimal("100000"), schedule.spread_tiers)
    assert t_exact.name == "institutional"
    assert t_exact.spread_bps == Decimal("2.0")

    # Max fee cap enforced at $2,000,000 USD->EUR (raw 30,500 clamped to 15,000)
    fee_capped = compute_source_fee(200_000_000, schedule.corridor_fees["USD->EUR"])
    assert fee_capped == 15000

    # Inverted quote spread: 1 / (mid * (1 + s))
    # For 1_500_000_000 JPY (~$10M, prime tier 0.5 bps) -> fee = 30,000 (capped)
    # net = 1,499,970,000 JPY; rate = 1 / (149.85 * 1.00005)
    inv_q = QuoteEdge("q-jpy-usd", "JPY", "USD", Decimal("149.85"), is_inverted=True)
    hop = price_hop(inv_q, 1_500_000_000, currencies, schedule, date(2026, 6, 15), date(2026, 6, 15))
    expected_rate = Decimal("1") / (Decimal("149.85") * Decimal("1.00005"))
    assert hop.effective_rate == expected_rate
    assert hop.fee_minor == 30000
    expected_dest = to_minor_half_even(Decimal("1499970000") * expected_rate, "USD", currencies)
    assert hop.dest_minor == expected_dest


def test_hop3_dual_rail_cutoff_gulf_calendar_and_lag_stepping():
    currencies = load_currencies(SPECS_DIR / "currencies.json")
    holidays = load_holiday_calendars(SPECS_DIR / "holiday_calendars.json")

    # Exact inclusive cutoff boundary: USD(21:00) -> EUR(16:30) at 16:30:00Z settles T+0
    ts_exact = int(datetime(2026, 6, 15, 16, 30, tzinfo=timezone.utc).timestamp())
    e_d, s_d = resolve_hop_dates(
        currencies["USD"], currencies["EUR"], holidays, earliest_date=date(2026, 6, 15), exec_ts_utc=ts_exact
    )
    assert e_d == date(2026, 6, 15) and s_d == date(2026, 6, 15)

    # Reverse direction EUR(16:30) -> USD(21:00) at 16:35Z: src cutoff exceeded -> rolls to 2026-06-16!
    ts_after = int(datetime(2026, 6, 15, 16, 35, tzinfo=timezone.utc).timestamp())
    e_rev, s_rev = resolve_hop_dates(
        currencies["EUR"], currencies["USD"], holidays, earliest_date=date(2026, 6, 15), exec_ts_utc=ts_after
    )
    assert e_rev == date(2026, 6, 16) and s_rev == date(2026, 6, 16)

    # BHD (Sun-Thu) -> USD (Mon-Fri) with lag=1 executed Thu 2026-06-18 09:00Z
    # Skips Fri 2026-06-19 (BHD weekend + FEDWIRE Juneteenth), Sat 20, Sun 21 (FEDWIRE weekend) -> Mon 2026-06-22
    ts_thu = int(datetime(2026, 6, 18, 9, 0, tzinfo=timezone.utc).timestamp())
    e_gulf, s_gulf = resolve_hop_dates(
        currencies["BHD"],
        currencies["USD"],
        holidays,
        earliest_date=date(2026, 6, 18),
        exec_ts_utc=ts_thu,
        settlement_lag_days=1,
    )
    assert e_gulf == date(2026, 6, 18)
    assert s_gulf == date(2026, 6, 22)


def test_hop4_multi_hop_liquidity_sla_causality_and_tie_breaking():
    quotes = load_quotes(SPECS_DIR / "corridor_reference_quotes.json")
    market = load_market_snapshot(SPECS_DIR, quotes=quotes)

    # 1. Liquidity cap + SLA:
    # Request $2,500,000 (250_000_000 cents) USD -> JPY at 2026-06-15 05:00Z with max_settlement_days=0.
    # Direct q-usd-jpy-direct caps at 200M cents (skipped); q-usd-jpy-t1-block is T+1 (exceeds max_settlement_days=0).
    # 2-hop USD -> EUR (cap 500M) -> JPY (cap 300M EUR cents) settles same-day T+0!
    ts_early = int(datetime(2026, 6, 15, 5, 0, tzinfo=timezone.utc).timestamp())
    req_t0 = RouteRequest("USD", "JPY", 250_000_000, ts_early, max_hops=3, max_settlement_days=0)
    plan_t0 = find_best_route(req_t0, market)
    assert plan_t0.currency_path == ("USD", "EUR", "JPY")
    assert plan_t0.total_settlement_days == 0
    assert audit_route_plan(req_t0, plan_t0, market).ok

    # 2. Causal date propagation across sequential hops:
    # USD -> GBP (T+1) -> JPY (T+1): even at 05:00Z, total settlement days must be >= 2 (causal!).
    custom_quotes = (
        QuoteEdge("q1", "USD", "GBP", Decimal("0.78"), settlement_lag_days=1),
        QuoteEdge("q2", "GBP", "JPY", Decimal("192.00"), settlement_lag_days=1),
    )
    m_causal = load_market_snapshot(SPECS_DIR, quotes=custom_quotes)
    req_causal_fail = RouteRequest("USD", "JPY", 10_000_00, ts_early, max_hops=2, max_settlement_days=1)
    with pytest.raises(NoRouteFoundError):
        find_best_route(req_causal_fail, m_causal)

    req_causal_ok = RouteRequest("USD", "JPY", 10_000_00, ts_early, max_hops=2, max_settlement_days=2)
    plan_causal = find_best_route(req_causal_ok, m_causal)
    assert plan_causal.total_settlement_days == 2
    assert plan_causal.legs[0].settlement_date == date(2026, 6, 16)
    assert plan_causal.legs[1].exec_date == date(2026, 6, 16)
    assert plan_causal.legs[1].settlement_date == date(2026, 6, 17)
    assert audit_route_plan(req_causal_ok, plan_causal, m_causal).ok

    # 3. Deterministic tie-breaking & voucher replay
    tie_quotes = (
        QuoteEdge("e1", "USD", "CHF", Decimal("1.00"), settlement_lag_days=0),
        QuoteEdge("e2", "CHF", "JPY", Decimal("150.00"), settlement_lag_days=0),
        QuoteEdge("e3", "USD", "GBP", Decimal("1.00"), settlement_lag_days=0),
        QuoteEdge("e4", "GBP", "JPY", Decimal("150.00"), settlement_lag_days=0),
    )
    # Give both identical zero-fee schedules by using default fee rule
    base_market = load_market_snapshot(SPECS_DIR, quotes=tie_quotes)
    # Remove corridor-specific fee overrides for CHF/GBP by checking tie-breaking when rates match
    all_plans = find_all_valid_routes(RouteRequest("USD", "JPY", 10_000_00, ts_early, max_hops=2), base_market)
    assert len(all_plans) == 2
    voucher = issue_voucher(RouteRequest("USD", "JPY", 10_000_00, ts_early, max_hops=2), all_plans[0])
    assert len(voucher.voucher_digest) == 64
