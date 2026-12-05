"""Deterministic FX batch simulation and voucher replay verifier.

Protected verification module: replays RouteRequests against MarketSnapshots
and verifies voucher digest stability.
"""
from __future__ import annotations

from dataclasses import dataclass

from .analytics import RouteAttribution, analyze_route_slippage
from .errors import NoRouteFoundError
from .ledger_audit import SettlementVoucher, issue_voucher
from .models import MarketSnapshot, RoutePlan, RouteRequest
from .router import find_best_route


@dataclass(frozen=True)
class BatchRouteResult:
    request_id: str
    found: bool
    plan: RoutePlan | None
    voucher: SettlementVoucher | None
    attribution: RouteAttribution | None
    error: str | None = None


def simulate_fx_batch(
    requests: list[tuple[str, RouteRequest]],
    market: MarketSnapshot,
) -> list[BatchRouteResult]:
    """Run deterministic route optimization and voucher issuance across a batch."""
    results: list[BatchRouteResult] = []
    for req_id, req in requests:
        try:
            plan = find_best_route(req, market)
            voucher = issue_voucher(req, plan)
            attr = analyze_route_slippage(plan, market)
            results.append(
                BatchRouteResult(
                    request_id=req_id,
                    found=True,
                    plan=plan,
                    voucher=voucher,
                    attribution=attr,
                )
            )
        except NoRouteFoundError as exc:
            results.append(
                BatchRouteResult(
                    request_id=req_id,
                    found=False,
                    plan=None,
                    voucher=None,
                    attribution=None,
                    error=str(exc),
                )
            )
    return results


def replay_and_verify_voucher(
    request: RouteRequest,
    market: MarketSnapshot,
    expected_digest: str,
) -> bool:
    """Recompute the optimal route and confirm exact SHA-256 voucher digest match."""
    plan = find_best_route(request, market)
    voucher = issue_voucher(request, plan)
    return voucher.voucher_digest == expected_digest
