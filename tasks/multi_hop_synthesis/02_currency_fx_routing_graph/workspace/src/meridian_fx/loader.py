"""JSON spec loaders for MeridianFX."""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from .models import CurrencySpec, FeeRule, FeeSchedule, MarketSnapshot, QuoteEdge, SpreadTier


def load_currencies(path: str | Path) -> dict[str, CurrencySpec]:
    """Load CurrencySpec definitions from specs/currencies.json."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    out: dict[str, CurrencySpec] = {}
    for code, entry in raw.get("currencies", {}).items():
        out[code] = CurrencySpec(
            code=code,
            minor_digits=int(entry["minor_digits"]),
            clearing_rail=str(entry["clearing_rail"]),
            weekend_days=tuple(int(d) for d in entry["weekend_days"]),
            cutoff_utc=str(entry["cutoff_utc"]),
            usd_per_unit=Decimal(str(entry["usd_per_unit"])),
        )
    return out


def _parse_fee_rule(entry: dict) -> FeeRule:
    return FeeRule(
        fixed_fee_minor=int(entry["fixed_fee_minor"]),
        fee_bps=Decimal(str(entry["fee_bps"])),
        min_fee_minor=int(entry.get("min_fee_minor", 0)),
        max_fee_minor=int(entry["max_fee_minor"]) if entry.get("max_fee_minor") is not None else None,
    )


def load_fee_schedule(path: str | Path) -> FeeSchedule:
    """Load SpreadTiers and corridor FeeRules from specs/fee_schedules.json."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    tiers = tuple(
        SpreadTier(
            name=str(t["name"]),
            min_usd=Decimal(str(t["min_usd"])),
            max_usd=Decimal(str(t["max_usd"])) if t.get("max_usd") is not None else None,
            spread_bps=Decimal(str(t["spread_bps"])),
        )
        for t in raw.get("spread_tiers", ())
    )
    default_rule = _parse_fee_rule(raw["default_fee_rule"])
    corridor_fees = {
        k: _parse_fee_rule(v) for k, v in raw.get("corridor_fees", {}).items()
    }
    return FeeSchedule(
        spread_tiers=tiers,
        default_fee_rule=default_rule,
        corridor_fees=corridor_fees,
    )


def load_holiday_calendars(path: str | Path) -> dict[str, frozenset[date]]:
    """Load clearing-rail holiday sets from specs/holiday_calendars.json."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return {
        rail: frozenset(date.fromisoformat(d) for d in dates)
        for rail, dates in raw.get("rails", {}).items()
    }


def load_quotes(path: str | Path) -> tuple[QuoteEdge, ...]:
    """Load QuoteEdge definitions from a quote-book JSON file."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return tuple(
        QuoteEdge(
            quote_id=str(q["quote_id"]),
            source_ccy=str(q["source_ccy"]),
            dest_ccy=str(q["dest_ccy"]),
            mid_rate=Decimal(str(q["mid_rate"])),
            is_inverted=bool(q.get("is_inverted", False)),
            max_notional_minor=int(q["max_notional_minor"]) if q.get("max_notional_minor") is not None else None,
            settlement_lag_days=int(q.get("settlement_lag_days", 0)),
            valid_until_utc=int(q["valid_until_utc"]) if q.get("valid_until_utc") is not None else None,
        )
        for q in raw.get("quotes", ())
    )


def load_market_snapshot(
    specs_dir: str | Path,
    quotes: tuple[QuoteEdge, ...] = (),
) -> MarketSnapshot:
    """Load a complete MarketSnapshot from a specs directory."""
    d = Path(specs_dir)
    return MarketSnapshot(
        currencies=load_currencies(d / "currencies.json"),
        fee_schedule=load_fee_schedule(d / "fee_schedules.json"),
        holidays_by_rail=load_holiday_calendars(d / "holiday_calendars.json"),
        quotes=quotes,
    )
