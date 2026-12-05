"""Immutable domain models for MeridianFX.

Protected contract module: downstream settlement systems and ledger_audit
depend on these exact dataclasses and field types.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class CurrencySpec:
    code: str
    minor_digits: int
    clearing_rail: str
    weekend_days: tuple[int, ...]
    cutoff_utc: str
    usd_per_unit: Decimal


@dataclass(frozen=True)
class SpreadTier:
    name: str
    min_usd: Decimal
    max_usd: Decimal | None
    spread_bps: Decimal


@dataclass(frozen=True)
class FeeRule:
    fixed_fee_minor: int
    fee_bps: Decimal
    min_fee_minor: int = 0
    max_fee_minor: int | None = None


@dataclass(frozen=True)
class FeeSchedule:
    spread_tiers: tuple[SpreadTier, ...]
    default_fee_rule: FeeRule
    corridor_fees: dict[str, FeeRule] = field(default_factory=dict)


@dataclass(frozen=True)
class QuoteEdge:
    quote_id: str
    source_ccy: str
    dest_ccy: str
    mid_rate: Decimal
    is_inverted: bool = False
    max_notional_minor: int | None = None
    settlement_lag_days: int = 0
    valid_until_utc: int | None = None


@dataclass(frozen=True)
class HopExecution:
    quote_id: str
    source_ccy: str
    dest_ccy: str
    gross_source_minor: int
    fee_minor: int
    net_source_minor: int
    dest_minor: int
    tier_name: str
    applied_spread_bps: Decimal
    effective_rate: Decimal
    exec_date: date
    settlement_date: date


@dataclass(frozen=True)
class RouteRequest:
    source_ccy: str
    dest_ccy: str
    gross_source_minor: int
    exec_ts_utc: int
    max_hops: int = 3
    max_settlement_days: int | None = None


@dataclass(frozen=True)
class RoutePlan:
    source_ccy: str
    dest_ccy: str
    gross_source_minor: int
    dest_minor: int
    total_settlement_days: int
    currency_path: tuple[str, ...]
    legs: tuple[HopExecution, ...]


@dataclass(frozen=True)
class MarketSnapshot:
    currencies: dict[str, CurrencySpec]
    fee_schedule: FeeSchedule
    holidays_by_rail: dict[str, frozenset[date]]
    quotes: tuple[QuoteEdge, ...]
