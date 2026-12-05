"""Clearing-rail holiday calendar, cutoff, and causal hop date resolution."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from .models import CurrencySpec


def parse_cutoff_utc(cutoff_hhmm: str) -> tuple[int, int]:
    """Parse an 'HH:MM' UTC cutoff string into (hour, minute)."""
    hh, mm = cutoff_hhmm.split(":", 1)
    return int(hh), int(mm)


def is_business_day(
    day: date,
    spec: CurrencySpec,
    holidays_by_rail: dict[str, frozenset[date]],
) -> bool:
    """Return True if `day` is a settlement business day for `spec`."""
    if day.isoweekday() in spec.weekend_days:
        return False
    rail_holidays = holidays_by_rail.get(spec.clearing_rail, frozenset())
    return day not in rail_holidays


def resolve_hop_dates(
    src_spec: CurrencySpec,
    dst_spec: CurrencySpec,
    holidays_by_rail: dict[str, frozenset[date]],
    *,
    earliest_date: date,
    exec_ts_utc: int,
    settlement_lag_days: int = 0,
) -> tuple[date, date]:
    """Resolve (exec_date, settlement_date) for a single FX hop."""
    dt = datetime.fromtimestamp(exec_ts_utc, tz=timezone.utc)
    ts_date = dt.date()
    ts_hhmm = (dt.hour, dt.minute)

    candidate = max(earliest_date, ts_date)
    effective_hhmm = (0, 0) if candidate > ts_date else ts_hhmm

    combined_cutoff = min(parse_cutoff_utc(src_spec.cutoff_utc), parse_cutoff_utc(dst_spec.cutoff_utc))
    while True:
        if (
            is_business_day(candidate, src_spec, holidays_by_rail)
            and is_business_day(candidate, dst_spec, holidays_by_rail)
            and effective_hhmm <= combined_cutoff
        ):
            break
        candidate += timedelta(days=1)
        effective_hhmm = (0, 0)

    exec_date = candidate
    settle = exec_date
    remaining = settlement_lag_days
    while remaining > 0:
        settle += timedelta(days=1)
        if is_business_day(settle, src_spec, holidays_by_rail) and is_business_day(
            settle, dst_spec, holidays_by_rail
        ):
            remaining -= 1

    return exec_date, settle
