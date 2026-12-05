"""Corridor compliance and ticket-limit validation for MeridianFX.

Protected compliance module: validates RoutePlans against
specs/treasury_corridor_matrix.json policy limits.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .models import MarketSnapshot, RoutePlan
from .rounding import to_major


@dataclass(frozen=True)
class CorridorPolicy:
    corridor: str
    cls_eligible: bool
    max_single_ticket_usd: Decimal
    preferred_settlement: str
    requires_dual_rail_cutoff: bool


def load_corridor_policies(path: str | Path) -> dict[str, CorridorPolicy]:
    """Load CorridorPolicy rules from specs/treasury_corridor_matrix.json."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    out: dict[str, CorridorPolicy] = {}
    for corridor, entry in raw.get("corridor_policies", {}).items():
        out[corridor] = CorridorPolicy(
            corridor=corridor,
            cls_eligible=bool(entry["cls_eligible"]),
            max_single_ticket_usd=Decimal(str(entry["max_single_ticket_usd"])),
            preferred_settlement=str(entry["preferred_settlement"]),
            requires_dual_rail_cutoff=bool(entry["requires_dual_rail_cutoff"]),
        )
    return out


def check_plan_corridor_compliance(
    plan: RoutePlan,
    market: MarketSnapshot,
    policies: dict[str, CorridorPolicy],
) -> list[str]:
    """Return compliance warnings/breaches for each leg in `plan`."""
    breaches: list[str] = []
    for leg in plan.legs:
        key = f"{leg.source_ccy}->{leg.dest_ccy}"
        pol = policies.get(key)
        if pol is None:
            continue
        src_spec = market.currencies[leg.source_ccy]
        usd_amt = to_major(leg.gross_source_minor, leg.source_ccy, market.currencies) * src_spec.usd_per_unit
        if usd_amt > pol.max_single_ticket_usd:
            breaches.append(
                f"{key}: notional ${usd_amt:.2f} exceeds max_single_ticket_usd ${pol.max_single_ticket_usd:.2f}"
            )
    return breaches


def is_route_cls_eligible(
    plan: RoutePlan,
    policies: dict[str, CorridorPolicy],
) -> bool:
    """Return True iff every leg in `plan` clears over a CLS-eligible corridor."""
    if not plan.legs:
        return False
    for leg in plan.legs:
        key = f"{leg.source_ccy}->{leg.dest_ccy}"
        pol = policies.get(key)
        if pol is None or not pol.cls_eligible:
            return False
    return True


def summarize_rail_cutoffs(market: MarketSnapshot) -> dict[str, str]:
    """Return sorted mapping of currency code -> 'RAIL@HH:MMZ' for audit headers."""
    return {
        code: f"{spec.clearing_rail}@{spec.cutoff_utc}Z"
        for code, spec in sorted(market.currencies.items())
    }
