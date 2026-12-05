"""Smoke tests for basic direct and 2-hop FX routing + voucher issuance."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from meridian_fx import QuoteEdge, RouteRequest, find_best_route, issue_voucher, load_market_snapshot
from meridian_fx.analytics import analyze_route_slippage


SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_smoke_two_hop_beats_direct_and_emits_voucher():
    quotes = (
        QuoteEdge("q-usd-jpy", "USD", "JPY", Decimal("149.10"), max_notional_minor=50_000_00),
        QuoteEdge("q-usd-eur", "USD", "EUR", Decimal("0.9200"), max_notional_minor=50_000_00),
        QuoteEdge("q-eur-jpy", "EUR", "JPY", Decimal("163.50"), max_notional_minor=50_000_00),
    )
    market = load_market_snapshot(SPECS_DIR, quotes=quotes)
    ts = int(datetime(2026, 6, 15, 5, 0, tzinfo=timezone.utc).timestamp())
    req = RouteRequest("USD", "JPY", 25_000_00, ts, max_hops=3, max_settlement_days=2)

    plan = find_best_route(req, market)
    assert plan.currency_path == ("USD", "EUR", "JPY")
    assert plan.dest_minor > 0

    voucher = issue_voucher(req, plan)
    assert voucher.voucher_digest
    assert len(voucher.leg_digests) == 2

    attr = analyze_route_slippage(plan, market)
    assert attr.hop_count == 2
