"""Smoke tests for quote-book loading, Nostro ledger, and batch replay."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from meridian_fx import RouteRequest, load_market_snapshot
from meridian_fx.compliance import check_plan_corridor_compliance, load_corridor_policies
from meridian_fx.liquidity import NostroLedger, aggregate_settlement_schedule, validate_quote_graph_reachability
from meridian_fx.loader import load_quotes
from meridian_fx.plan_audit import audit_route_plan
from meridian_fx.replay import replay_and_verify_voucher, simulate_fx_batch


SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_smoke_reference_quote_book_and_nostro_schedule():
    quotes = load_quotes(SPECS_DIR / "corridor_reference_quotes.json")
    market = load_market_snapshot(SPECS_DIR, quotes=quotes)
    policies = load_corridor_policies(SPECS_DIR / "treasury_corridor_matrix.json")
    paths = validate_quote_graph_reachability(market, "USD", "JPY")
    assert ("USD", "JPY") in paths
    assert ("USD", "EUR", "JPY") in paths

    ts = int(datetime(2026, 6, 15, 5, 0, tzinfo=timezone.utc).timestamp())
    req = RouteRequest("USD", "JPY", 50_000_00, ts, max_hops=3, max_settlement_days=2)
    batch = simulate_fx_batch([("tx-1", req)], market)
    assert len(batch) == 1
    assert batch[0].found and batch[0].plan is not None and batch[0].voucher is not None
    assert replay_and_verify_voucher(req, market, batch[0].voucher.voucher_digest)
    audit = audit_route_plan(req, batch[0].plan, market)
    assert audit.ok, audit.violations
    assert not check_plan_corridor_compliance(batch[0].plan, market, policies)

    ledger = NostroLedger({"USD": 100_000_00})
    ledger.apply_plan(batch[0].plan)
    assert ledger.balances_minor["USD"] == 50_000_00
    assert ledger.balances_minor["JPY"] == batch[0].plan.dest_minor

    buckets = aggregate_settlement_schedule([batch[0].plan], market)
    assert len(buckets) >= 2
