"""Canonical settlement voucher generation and deterministic digesting.

Protected audit module: all settlement vouchers must be emitted through
issue_voucher() without changing canonical serialization.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .models import RoutePlan, RouteRequest


@dataclass(frozen=True)
class SettlementVoucher:
    source_ccy: str
    dest_ccy: str
    gross_source_minor: int
    dest_minor: int
    exec_ts_utc: int
    total_settlement_days: int
    currency_path: tuple[str, ...]
    leg_digests: tuple[str, ...]
    voucher_digest: str


def _leg_payload(leg) -> dict[str, object]:
    return {
        "quote_id": leg.quote_id,
        "source_ccy": leg.source_ccy,
        "dest_ccy": leg.dest_ccy,
        "gross_source_minor": leg.gross_source_minor,
        "fee_minor": leg.fee_minor,
        "net_source_minor": leg.net_source_minor,
        "dest_minor": leg.dest_minor,
        "tier_name": leg.tier_name,
        "applied_spread_bps": format(leg.applied_spread_bps, "f"),
        "effective_rate": format(leg.effective_rate.normalize(), "f"),
        "exec_date": leg.exec_date.isoformat(),
        "settlement_date": leg.settlement_date.isoformat(),
    }


def issue_voucher(request: RouteRequest, plan: RoutePlan) -> SettlementVoucher:
    """Create a tamper-evident SettlementVoucher for an optimal RoutePlan."""
    leg_digests: list[str] = []
    leg_dicts: list[dict[str, object]] = []
    for leg in plan.legs:
        lp = _leg_payload(leg)
        leg_dicts.append(lp)
        raw_leg = json.dumps(lp, sort_keys=True, separators=(",", ":")).encode("utf-8")
        leg_digests.append(hashlib.sha256(raw_leg).hexdigest())

    body = {
        "source_ccy": plan.source_ccy,
        "dest_ccy": plan.dest_ccy,
        "gross_source_minor": plan.gross_source_minor,
        "dest_minor": plan.dest_minor,
        "exec_ts_utc": request.exec_ts_utc,
        "total_settlement_days": plan.total_settlement_days,
        "currency_path": list(plan.currency_path),
        "legs": leg_dicts,
    }
    raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    return SettlementVoucher(
        source_ccy=plan.source_ccy,
        dest_ccy=plan.dest_ccy,
        gross_source_minor=plan.gross_source_minor,
        dest_minor=plan.dest_minor,
        exec_ts_utc=request.exec_ts_utc,
        total_settlement_days=plan.total_settlement_days,
        currency_path=plan.currency_path,
        leg_digests=tuple(leg_digests),
        voucher_digest=digest,
    )
