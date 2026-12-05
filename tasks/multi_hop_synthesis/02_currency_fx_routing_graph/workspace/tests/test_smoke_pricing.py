"""Smoke tests for single-hop FX pricing, fees, and tiered spreads."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from meridian_fx import QuoteEdge, compute_source_fee, load_currencies, load_fee_schedule, price_hop, select_spread_tier


SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_smoke_single_hop_pricing_and_fee_rules():
    currencies = load_currencies(SPECS_DIR / "currencies.json")
    schedule = load_fee_schedule(SPECS_DIR / "fee_schedules.json")

    retail = select_spread_tier(Decimal("5000"), schedule.spread_tiers)
    assert retail.name == "retail"
    comm = select_spread_tier(Decimal("50000"), schedule.spread_tiers)
    assert comm.name == "commercial"

    fee = compute_source_fee(2_000_000, schedule.corridor_fees["USD->EUR"])
    assert fee == 800  # 500 fixed + 300 bps (20000 * 1.5 / 100)

    q = QuoteEdge("q-test", "USD", "EUR", Decimal("0.9200"))
    hop = price_hop(q, 2_000_000, currencies, schedule, date(2026, 6, 15), date(2026, 6, 15))
    assert hop.tier_name == "commercial"
    assert hop.net_source_minor == 1_999_200
    assert hop.dest_minor > 0
