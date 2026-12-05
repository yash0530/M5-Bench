"""Treasury FX routing validator & stress-test matrix builder.

Protected audit module: verifies route plan compliance against specs,
causal date ordering, liquidity limits, and SLA guarantees.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from .calendar import is_business_day
from .models import MarketSnapshot, RoutePlan, RouteRequest


@dataclass(frozen=True)
class PlanAuditReport:
    ok: bool
    violations: tuple[str, ...]


def audit_route_plan(
    request: RouteRequest,
    plan: RoutePlan,
    market: MarketSnapshot,
) -> PlanAuditReport:
    """Independently verify that a RoutePlan obeys all spec invariants."""
    violations: list[str] = []
    if plan.source_ccy != request.source_ccy or plan.dest_ccy != request.dest_ccy:
        violations.append("endpoint_mismatch")
    if plan.gross_source_minor != request.gross_source_minor:
        violations.append("gross_mismatch")
    if len(plan.legs) == 0 or len(plan.legs) > request.max_hops:
        violations.append("hop_count_out_of_bounds")
    if len(set(plan.currency_path)) != len(plan.currency_path):
        violations.append("currency_cycle_detected")

    quote_map = {q.quote_id: q for q in market.quotes}
    req_date = datetime.fromtimestamp(request.exec_ts_utc, tz=timezone.utc).date()
    prev_settle = req_date
    expected_minor = request.gross_source_minor

    for idx, leg in enumerate(plan.legs):
        if leg.gross_source_minor != expected_minor:
            violations.append(f"leg_{idx}_input_mismatch")
        q = quote_map.get(leg.quote_id)
        if q is None:
            violations.append(f"leg_{idx}_unknown_quote")
        else:
            if q.max_notional_minor is not None and leg.gross_source_minor > q.max_notional_minor:
                violations.append(f"leg_{idx}_exceeds_max_notional")
            if q.valid_until_utc is not None and request.exec_ts_utc > q.valid_until_utc:
                violations.append(f"leg_{idx}_expired_quote")
        if leg.exec_date < prev_settle:
            violations.append(f"leg_{idx}_non_causal_exec_date")
        if leg.settlement_date < leg.exec_date:
            violations.append(f"leg_{idx}_settle_before_exec")
        src_spec = market.currencies[leg.source_ccy]
        dst_spec = market.currencies[leg.dest_ccy]
        if not is_business_day(leg.exec_date, src_spec, market.holidays_by_rail):
            violations.append(f"leg_{idx}_exec_not_src_bday")
        if not is_business_day(leg.exec_date, dst_spec, market.holidays_by_rail):
            violations.append(f"leg_{idx}_exec_not_dst_bday")
        if not is_business_day(leg.settlement_date, src_spec, market.holidays_by_rail):
            violations.append(f"leg_{idx}_settle_not_src_bday")
        if not is_business_day(leg.settlement_date, dst_spec, market.holidays_by_rail):
            violations.append(f"leg_{idx}_settle_not_dst_bday")
        prev_settle = leg.settlement_date
        expected_minor = leg.dest_minor

    if plan.legs:
        actual_days = (plan.legs[-1].settlement_date - req_date).days
        if actual_days != plan.total_settlement_days:
            violations.append("settlement_days_mismatch")
        if request.max_settlement_days is not None and actual_days > request.max_settlement_days:
            violations.append("sla_exceeded")

    return PlanAuditReport(ok=not violations, violations=tuple(violations))
