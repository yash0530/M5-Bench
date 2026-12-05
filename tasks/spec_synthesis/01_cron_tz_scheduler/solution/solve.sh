#!/usr/bin/env bash
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

cat > src/crontz/scheduler.py <<'PYEOF'
"""Vixie 5-field cron parser and zoneinfo DST-aware scheduler."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Iterator
from zoneinfo import ZoneInfo


class CronParseError(ValueError):
    """Raised when a cron expression cannot be parsed or is invalid."""


class NoOccurrenceError(ValueError):
    """Raised when no matching occurrence exists within the search horizon."""


@dataclass(frozen=True)
class CronSchedule:
    expression: str
    minutes: frozenset[int]
    hours: frozenset[int]
    days_of_month: frozenset[int]
    months: frozenset[int]
    days_of_week: frozenset[int]
    dom_restricted: bool
    dow_restricted: bool


_MACROS: dict[str, str] = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

_MONTH_NAMES: dict[str, int] = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

_DOW_NAMES: dict[str, int] = {
    "sun": 0,
    "mon": 1,
    "tue": 2,
    "wed": 3,
    "thu": 4,
    "fri": 5,
    "sat": 6,
}


def _parse_atom(
    token: str,
    min_val: int,
    max_val: int,
    names: dict[str, int] | None,
    *,
    is_range_end: bool = False,
    range_start_val: int | None = None,
) -> int:
    low = token.lower()
    if names and low in names:
        val = names[low]
        if is_range_end and names is _DOW_NAMES and val == 0 and range_start_val is not None and range_start_val > 0:
            return 7
        return val
    if not token.isdigit():
        raise CronParseError(f"invalid cron token: {token!r}")
    val = int(token)
    if val < min_val or val > max_val:
        raise CronParseError(f"value {val} out of range [{min_val}, {max_val}]")
    return val


def _parse_field(
    raw: str,
    min_val: int,
    max_val: int,
    *,
    names: dict[str, int] | None = None,
    normalize_dow: bool = False,
) -> frozenset[int]:
    if not raw:
        raise CronParseError("empty cron field")
    result: set[int] = set()
    for part in raw.split(","):
        if not part:
            raise CronParseError(f"empty list item in field: {raw!r}")
        halves = part.split("/")
        if len(halves) > 2:
            raise CronParseError(f"invalid step syntax: {part!r}")
        base = halves[0]
        step = 1
        if len(halves) == 2:
            if not halves[1].isdigit():
                raise CronParseError(f"invalid step value: {part!r}")
            step = int(halves[1])
            if step <= 0:
                raise CronParseError(f"step must be positive: {part!r}")

        if base == "*":
            lo, hi = min_val, max_val
        elif "-" in base:
            bounds = base.split("-")
            if len(bounds) != 2 or not bounds[0] or not bounds[1]:
                raise CronParseError(f"invalid range: {part!r}")
            lo = _parse_atom(bounds[0], min_val, max_val, names)
            hi = _parse_atom(bounds[1], min_val, max_val, names, is_range_end=True, range_start_val=lo)
            if lo > hi:
                raise CronParseError(f"range start {lo} > end {hi} in {part!r}")
        else:
            lo = _parse_atom(base, min_val, max_val, names)
            hi = max_val if len(halves) == 2 else lo

        for v in range(lo, hi + 1, step):
            result.add(0 if (normalize_dow and v == 7) else v)

    if not result:
        raise CronParseError(f"field produced no values: {raw!r}")
    return frozenset(result)


def parse_cron(expr: str) -> CronSchedule:
    """Parse a 5-field Vixie cron expression or standard @macro."""
    if not isinstance(expr, str):
        raise CronParseError("cron expression must be a string")
    stripped = expr.strip()
    if not stripped:
        raise CronParseError("empty cron expression")
    if stripped.startswith("@"):
        expanded = _MACROS.get(stripped.lower())
        if expanded is None:
            raise CronParseError(f"unknown cron macro: {stripped!r}")
        raw_expr = expanded
    else:
        raw_expr = stripped

    fields = raw_expr.split()
    if len(fields) != 5:
        raise CronParseError(f"expected 5 cron fields, got {len(fields)}: {expr!r}")

    f_min, f_hour, f_dom, f_month, f_dow = fields
    minutes = _parse_field(f_min, 0, 59)
    hours = _parse_field(f_hour, 0, 23)
    days_of_month = _parse_field(f_dom, 1, 31)
    months = _parse_field(f_month, 1, 12, names=_MONTH_NAMES)
    days_of_week = _parse_field(f_dow, 0, 7, names=_DOW_NAMES, normalize_dow=True)

    return CronSchedule(
        expression=stripped,
        minutes=minutes,
        hours=hours,
        days_of_month=days_of_month,
        months=months,
        days_of_week=days_of_week,
        dom_restricted=(f_dom != "*"),
        dow_restricted=(f_dow != "*"),
    )


def _as_schedule(expr: str | CronSchedule) -> CronSchedule:
    return expr if isinstance(expr, CronSchedule) else parse_cron(expr)


def _as_zoneinfo(tz: str | ZoneInfo) -> ZoneInfo:
    return tz if isinstance(tz, ZoneInfo) else ZoneInfo(tz)


def _day_matches(sched: CronSchedule, d: date) -> bool:
    cron_dow = (d.weekday() + 1) % 7
    dom_ok = d.day in sched.days_of_month
    dow_ok = cron_dow in sched.days_of_week
    if sched.dom_restricted and sched.dow_restricted:
        return dom_ok or dow_ok
    if sched.dom_restricted:
        return dom_ok
    if sched.dow_restricted:
        return dow_ok
    return True


def _wall_time_exists(dt0: datetime, zi: ZoneInfo) -> bool:
    rt = dt0.astimezone(timezone.utc).astimezone(zi)
    return (rt.year, rt.month, rt.day, rt.hour, rt.minute) == (
        dt0.year,
        dt0.month,
        dt0.day,
        dt0.hour,
        dt0.minute,
    )


def next_occurrence(
    expr: str | CronSchedule,
    after: datetime,
    tz: str | ZoneInfo = "UTC",
    *,
    inclusive: bool = False,
    max_years: int = 8,
) -> datetime:
    """Return the next matching timezone-aware occurrence in tz."""
    if after.tzinfo is None or after.utcoffset() is None:
        raise ValueError("after must be a timezone-aware datetime")
    if max_years < 0:
        raise ValueError("max_years must be >= 0")

    sched = _as_schedule(expr)
    zi = _as_zoneinfo(tz)

    after_utc = after.astimezone(timezone.utc)
    after_local = after_utc.astimezone(zi)

    start_date = after_local.date() - timedelta(days=1)
    end_year = after_local.year + max_years

    sorted_months = sorted(sched.months)
    sorted_hours = sorted(sched.hours)
    sorted_minutes = sorted(sched.minutes)

    for year in range(start_date.year, end_year + 1):
        for month in sorted_months:
            if year == start_date.year and month < start_date.month:
                continue
            dim = calendar.monthrange(year, month)[1]
            first_day = start_date.day if (year == start_date.year and month == start_date.month) else 1
            for day in range(first_day, dim + 1):
                d = date(year, month, day)
                if not _day_matches(sched, d):
                    continue
                for hour in sorted_hours:
                    for minute in sorted_minutes:
                        cand = datetime(year, month, day, hour, minute, 0, tzinfo=zi, fold=0)
                        if not _wall_time_exists(cand, zi):
                            continue
                        cand_utc = cand.astimezone(timezone.utc)
                        if (cand_utc >= after_utc) if inclusive else (cand_utc > after_utc):
                            return cand

    raise NoOccurrenceError(f"no occurrence found for {sched.expression!r} within {max_years} years")


def iter_occurrences(
    expr: str | CronSchedule,
    after: datetime,
    tz: str | ZoneInfo = "UTC",
    *,
    count: int | None = None,
    until: datetime | None = None,
    inclusive: bool = False,
    max_years: int = 8,
) -> Iterator[datetime]:
    """Yield successive matching occurrences lazily."""
    if after.tzinfo is None or after.utcoffset() is None:
        raise ValueError("after must be a timezone-aware datetime")
    if until is not None and (until.tzinfo is None or until.utcoffset() is None):
        raise ValueError("until must be a timezone-aware datetime")
    if count is not None and count < 0:
        raise ValueError("count must be >= 0")

    sched = _as_schedule(expr)
    zi = _as_zoneinfo(tz)
    until_utc = until.astimezone(timezone.utc) if until is not None else None

    yielded = 0
    cursor = after
    first_inclusive = inclusive

    while count is None or yielded < count:
        try:
            nxt = next_occurrence(sched, cursor, zi, inclusive=first_inclusive, max_years=max_years)
        except NoOccurrenceError:
            return
        if until_utc is not None and nxt.astimezone(timezone.utc) > until_utc:
            return
        yield nxt
        yielded += 1
        cursor = nxt
        first_inclusive = False


def matches_cron(
    expr: str | CronSchedule,
    dt: datetime,
    tz: str | ZoneInfo | None = None,
) -> bool:
    """Return True if dt matches the cron schedule as a valid non-deduplicated instant."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("dt must be a timezone-aware datetime")

    sched = _as_schedule(expr)
    if tz is not None:
        zi: ZoneInfo | object = _as_zoneinfo(tz)
        dt_loc = dt.astimezone(zi)  # type: ignore[arg-type]
    else:
        dt_loc = dt
        zi = dt.tzinfo

    if dt_loc.month not in sched.months:
        return False
    if not _day_matches(sched, dt_loc.date()):
        return False
    if dt_loc.hour not in sched.hours or dt_loc.minute not in sched.minutes:
        return False

    canonical = datetime(
        dt_loc.year,
        dt_loc.month,
        dt_loc.day,
        dt_loc.hour,
        dt_loc.minute,
        0,
        tzinfo=zi,  # type: ignore[arg-type]
        fold=0,
    )
    rt = canonical.astimezone(timezone.utc).astimezone(zi)  # type: ignore[arg-type]
    if (rt.year, rt.month, rt.day, rt.hour, rt.minute) != (
        dt_loc.year,
        dt_loc.month,
        dt_loc.day,
        dt_loc.hour,
        dt_loc.minute,
    ):
        return False

    return dt_loc.utcoffset() == canonical.utcoffset()
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for DOM/DOW OR-semantics, leap years, and DST gaps/folds."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from crontz import iter_occurrences, matches_cron, next_occurrence


def test_dom_dow_or_semantics():
    # 13th of month OR Friday in June 2024 (June 7, 13, 14, 21, 28)
    after = datetime(2024, 6, 1, 0, 0, tzinfo=timezone.utc)
    days = [dt.day for dt in iter_occurrences("0 12 13 * 5", after, "UTC", count=5)]
    assert days == [7, 13, 14, 21, 28]


def test_dst_spring_forward_and_fall_back_fold_dedup():
    ny = "America/New_York"
    # Spring forward: 2024-03-10 02:30 does not exist -> skips to 2024-03-11
    spring_before = datetime(2024, 3, 10, 1, 0, tzinfo=ZoneInfo(ny))
    assert next_occurrence("30 2 * * *", spring_before, ny) == datetime(2024, 3, 11, 2, 30, tzinfo=ZoneInfo(ny))

    # Fall back: 2024-11-03 01:30 fires ONCE on fold=0
    fall_before = datetime(2024, 11, 3, 0, 0, tzinfo=ZoneInfo(ny))
    occ = list(iter_occurrences("30 1 * * *", fall_before, ny, count=2))
    assert occ[0] == datetime(2024, 11, 3, 1, 30, tzinfo=ZoneInfo(ny), fold=0)
    assert occ[1] == datetime(2024, 11, 4, 1, 30, tzinfo=ZoneInfo(ny))
    assert not matches_cron("30 1 * * *", datetime(2024, 11, 3, 1, 30, tzinfo=ZoneInfo(ny), fold=1))


def test_leap_year_century_skip():
    after = datetime(2096, 2, 29, 0, 0, tzinfo=timezone.utc)
    assert next_occurrence("0 0 29 2 *", after, "UTC") == datetime(2104, 2, 29, 0, 0, tzinfo=ZoneInfo("UTC"))
PYEOF
