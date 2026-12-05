"""Smoke tests for basic clearing-rail calendar checks."""
from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

from meridian_fx import is_business_day, load_currencies, load_holiday_calendars, resolve_hop_dates


SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_smoke_weekday_and_same_day_settlement():
    currencies = load_currencies(SPECS_DIR / "currencies.json")
    holidays = load_holiday_calendars(SPECS_DIR / "holiday_calendars.json")

    mon = date(2026, 6, 15)
    assert is_business_day(mon, currencies["USD"], holidays)
    assert is_business_day(mon, currencies["EUR"], holidays)
    assert not is_business_day(date(2026, 6, 19), currencies["USD"], holidays)

    ts = int(datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc).timestamp())
    exec_d, settle_d = resolve_hop_dates(
        currencies["USD"],
        currencies["EUR"],
        holidays,
        earliest_date=mon,
        exec_ts_utc=ts,
    )
    assert exec_d == mon
    assert settle_d == mon
