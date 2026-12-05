"""MeridianFX multi-hop treasury FX routing and settlement engine."""
from __future__ import annotations

from .calendar import is_business_day, parse_cutoff_utc, resolve_hop_dates
from .errors import (
    InsufficientNotionalError,
    InvalidRouteRequestError,
    MeridianFXError,
    NoRouteFoundError,
    UnknownCurrencyError,
)
from .ledger_audit import SettlementVoucher, issue_voucher
from .loader import load_currencies, load_fee_schedule, load_holiday_calendars, load_market_snapshot
from .models import (
    CurrencySpec,
    FeeRule,
    FeeSchedule,
    HopExecution,
    MarketSnapshot,
    QuoteEdge,
    RoutePlan,
    RouteRequest,
    SpreadTier,
)
from .pricing import compute_source_fee, price_hop, select_spread_tier
from .rounding import round_minor_decimal, to_major, to_minor_half_even
from .router import find_all_valid_routes, find_best_route

__all__ = [
    "CurrencySpec",
    "FeeRule",
    "FeeSchedule",
    "HopExecution",
    "InsufficientNotionalError",
    "InvalidRouteRequestError",
    "MarketSnapshot",
    "MeridianFXError",
    "NoRouteFoundError",
    "QuoteEdge",
    "RoutePlan",
    "RouteRequest",
    "SettlementVoucher",
    "SpreadTier",
    "UnknownCurrencyError",
    "compute_source_fee",
    "find_all_valid_routes",
    "find_best_route",
    "is_business_day",
    "issue_voucher",
    "load_currencies",
    "load_fee_schedule",
    "load_holiday_calendars",
    "load_market_snapshot",
    "parse_cutoff_utc",
    "price_hop",
    "resolve_hop_dates",
    "round_minor_decimal",
    "select_spread_tier",
    "to_major",
    "to_minor_half_even",
]
