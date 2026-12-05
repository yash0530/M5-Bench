"""Hidden tests for crontz: parsing, Vixie OR-semantics, leap years, and DST gaps/folds."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from crontz import (
    CronParseError,
    NoOccurrenceError,
    iter_occurrences,
    matches_cron,
    next_occurrence,
    parse_cron,
)


def _same_schedule(a, b) -> bool:
    return (
        a.minutes == b.minutes
        and a.hours == b.hours
        and a.days_of_month == b.days_of_month
        and a.months == b.months
        and a.days_of_week == b.days_of_week
        and a.dom_restricted == b.dom_restricted
        and a.dow_restricted == b.dow_restricted
    )


def test_parse_macros_names_and_errors():
    assert _same_schedule(parse_cron("  @DAILY "), parse_cron("0 0 * * *"))
    assert _same_schedule(parse_cron("@yearly"), parse_cron("0 0 1 1 *"))
    assert _same_schedule(parse_cron("@Annually"), parse_cron("0 0 1 1 *"))
    assert _same_schedule(parse_cron("@monthly"), parse_cron("0 0 1 * *"))
    assert _same_schedule(parse_cron("@weekly"), parse_cron("0 0 * * 0"))
    assert _same_schedule(parse_cron("@midnight"), parse_cron("0 0 * * *"))
    assert _same_schedule(parse_cron("@hourly"), parse_cron("0 * * * *"))

    s = parse_cron("5/20 0-23/6 1,15 JAN-MAR MON-SUN")
    assert s.minutes == frozenset({5, 25, 45})
    assert s.hours == frozenset({0, 6, 12, 18})
    assert s.days_of_month == frozenset({1, 15})
    assert s.months == frozenset({1, 2, 3})
    assert s.days_of_week == frozenset({0, 1, 2, 3, 4, 5, 6})
    assert s.dom_restricted and s.dow_restricted

    s_sun = parse_cron("0 0 * * 7")
    assert s_sun.days_of_week == frozenset({0})
    assert not s_sun.dom_restricted and s_sun.dow_restricted

    s_fri_sun = parse_cron("0 0 * * FRI-SUN")
    assert s_fri_sun.days_of_week == frozenset({5, 6, 0})

    for bad in [
        "",
        "   ",
        "@reboot",
        "* * * *",
        "* * * * * *",
        "60 * * * *",
        "* 24 * * *",
        "* * 0 * *",
        "* * 32 * *",
        "* * * 13 *",
        "* * * * 8",
        "*/0 * * * *",
        "10-5 * * * *",
        "* * * * FRI-MON",
        "1,,2 * * * *",
        "abc * * * *",
    ]:
        with pytest.raises(CronParseError):
            parse_cron(bad)


def test_vixie_dom_dow_or_semantics():
    # Both DOM and DOW restricted -> OR union
    after = datetime(2024, 5, 31, 23, 59, tzinfo=timezone.utc)
    # June 2024: Fridays are 7, 14, 21, 28; 1st and 15th are Sat.
    occ = list(iter_occurrences("0 8 1,15 * 5", after, "UTC", count=6))
    assert [(d.month, d.day) for d in occ] == [
        (6, 1),
        (6, 7),
        (6, 14),
        (6, 15),
        (6, 21),
        (6, 28),
    ]

    # Only DOM restricted (DOW is '*')
    occ_dom = list(iter_occurrences("0 8 15 * *", after, "UTC", count=2))
    assert [(d.month, d.day) for d in occ_dom] == [(6, 15), (7, 15)]

    # Only DOW restricted (DOM is '*')
    occ_dow = list(iter_occurrences("0 8 * * 5", after, "UTC", count=3))
    assert [(d.month, d.day) for d in occ_dow] == [(6, 7), (6, 14), (6, 21)]


def test_leap_year_feb29_and_impossible_dates():
    # Standard 4-year leap jump
    d1 = next_occurrence("15 4 29 2 *", datetime(2024, 2, 29, 4, 15, tzinfo=timezone.utc), "UTC")
    assert d1 == datetime(2028, 2, 29, 4, 15, tzinfo=ZoneInfo("UTC"))

    # 8-year century non-leap jump: 2096 -> 2104 (2100 is not a leap year)
    t0 = time.perf_counter()
    d2 = next_occurrence("0 0 29 2 *", datetime(2096, 2, 29, 0, 0, tzinfo=timezone.utc), "UTC")
    dt = time.perf_counter() - t0
    assert d2 == datetime(2104, 2, 29, 0, 0, tzinfo=ZoneInfo("UTC"))
    assert dt < 0.25, f"Leap year search too slow: {dt:.3f}s"

    # Impossible calendar date (Feb 31) with DOW='*' must raise NoOccurrenceError
    with pytest.raises(NoOccurrenceError):
        next_occurrence("0 0 31 2 *", datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc), "UTC")

    # Feb 31 with DOW='1' (Monday) uses OR-semantics so Mondays in Feb still fire!
    d3 = next_occurrence("0 0 31 2 1", datetime(2024, 1, 31, 0, 0, tzinfo=timezone.utc), "UTC")
    assert d3 == datetime(2024, 2, 5, 0, 0, tzinfo=ZoneInfo("UTC"))


def test_dst_spring_forward_skipped_times():
    ny = ZoneInfo("America/New_York")
    # 2024-03-10: 01:59 EST (-05:00) -> 03:00 EDT (-04:00)
    # 02:30 does not exist on 2024-03-10 -> must skip to 2024-03-11 02:30
    after = datetime(2024, 3, 9, 12, 0, tzinfo=ny)
    occ = list(iter_occurrences("30 2 * * *", after, ny, count=2))
    assert occ == [
        datetime(2024, 3, 11, 2, 30, tzinfo=ny),
        datetime(2024, 3, 12, 2, 30, tzinfo=ny),
    ]

    # Every 20 minutes across the spring-forward boundary: 01:40 EST -> 03:00 EDT
    start = datetime(2024, 3, 10, 1, 20, tzinfo=ny)
    mins = list(iter_occurrences("*/20 * * * *", start, ny, count=3))
    assert mins == [
        datetime(2024, 3, 10, 1, 40, tzinfo=ny),
        datetime(2024, 3, 10, 3, 0, tzinfo=ny),
        datetime(2024, 3, 10, 3, 20, tzinfo=ny),
    ]

    # Half-hour DST jump: Australia/Lord_Howe springs forward 02:00 -> 02:30 on 2024-10-06
    lh = ZoneInfo("Australia/Lord_Howe")
    lh_start = datetime(2024, 10, 6, 1, 45, tzinfo=lh)
    lh_occ = list(iter_occurrences("*/15 * * * *", lh_start, lh, count=3))
    assert [(x.hour, x.minute) for x in lh_occ] == [(2, 30), (2, 45), (3, 0)]


def test_dst_fall_back_fold_deduplication():
    ny = ZoneInfo("America/New_York")
    # 2024-11-03: 01:00..01:59 occurs twice (fold=0 EDT -04:00, fold=1 EST -05:00)
    before = datetime(2024, 11, 3, 0, 30, tzinfo=ny)
    occ = list(iter_occurrences("15 1 * * *", before, ny, count=2))
    assert len(occ) == 2
    assert occ[0] == datetime(2024, 11, 3, 1, 15, tzinfo=ny, fold=0)
    assert occ[0].utcoffset().total_seconds() == -4 * 3600
    assert occ[1] == datetime(2024, 11, 4, 1, 15, tzinfo=ny, fold=0)
    assert occ[1].utcoffset().total_seconds() == -5 * 3600

    # Even when after is inside fold=0 (01:20 EDT) or fold=1 (01:10 EST), 01:15 does NOT re-fire on Nov 3
    in_fold0 = datetime(2024, 11, 3, 1, 20, tzinfo=ny, fold=0)
    assert next_occurrence("15 1 * * *", in_fold0, ny) == datetime(2024, 11, 4, 1, 15, tzinfo=ny)

    in_fold1 = datetime(2024, 11, 3, 1, 10, tzinfo=ny, fold=1)
    assert next_occurrence("15 1 * * *", in_fold1, ny) == datetime(2024, 11, 4, 1, 15, tzinfo=ny)

    # Every 30 minutes across fall-back: 01:00(f0), 01:30(f0), then 02:00(-05:00), skipping fold=1 pass
    start = datetime(2024, 11, 3, 0, 30, tzinfo=ny)
    half_hours = list(iter_occurrences("0,30 * * * *", start, ny, count=4))
    assert half_hours == [
        datetime(2024, 11, 3, 1, 0, tzinfo=ny, fold=0),
        datetime(2024, 11, 3, 1, 30, tzinfo=ny, fold=0),
        datetime(2024, 11, 3, 2, 0, tzinfo=ny, fold=0),
        datetime(2024, 11, 3, 2, 30, tzinfo=ny, fold=0),
    ]
    assert [x.utcoffset().total_seconds() for x in half_hours] == [-14400, -14400, -18000, -18000]

    # matches_cron must match fold=0, reject fold=1, and reject spring-forward gap times
    assert matches_cron("30 1 * * *", datetime(2024, 11, 3, 1, 30, tzinfo=ny, fold=0))
    assert not matches_cron("30 1 * * *", datetime(2024, 11, 3, 1, 30, tzinfo=ny, fold=1))
    assert not matches_cron("30 2 * * *", datetime(2024, 3, 10, 2, 30, tzinfo=ny, fold=0))


def test_inclusive_seconds_until_and_naive_errors():
    utc = ZoneInfo("UTC")
    exact = datetime(2024, 6, 1, 12, 0, 0, tzinfo=utc)
    assert next_occurrence("0 12 * * *", exact, utc, inclusive=True) == exact
    assert next_occurrence("0 12 * * *", exact, utc, inclusive=False) == datetime(2024, 6, 2, 12, 0, tzinfo=utc)

    with_sec = datetime(2024, 6, 1, 12, 0, 1, tzinfo=utc)
    assert next_occurrence("0 12 * * *", with_sec, utc, inclusive=True) == datetime(2024, 6, 2, 12, 0, tzinfo=utc)

    before_sec = datetime(2024, 6, 1, 11, 59, 59, tzinfo=utc)
    assert next_occurrence("0 12 * * *", before_sec, utc) == exact

    # Cross-timezone input `after`
    plus2 = datetime(2024, 6, 1, 13, 59, tzinfo=timezone.utc)
    # 13:59 UTC == 09:59 EDT in America/New_York
    ny_next = next_occurrence("0 10 * * *", plus2, "America/New_York")
    assert ny_next == datetime(2024, 6, 1, 10, 0, tzinfo=ZoneInfo("America/New_York"))

    # until + count=0
    assert list(iter_occurrences("0 * * * *", exact, utc, count=0)) == []
    until = datetime(2024, 6, 1, 14, 0, tzinfo=utc)
    assert list(iter_occurrences("0 * * * *", exact, utc, inclusive=True, until=until)) == [
        datetime(2024, 6, 1, 12, 0, tzinfo=utc),
        datetime(2024, 6, 1, 13, 0, tzinfo=utc),
        datetime(2024, 6, 1, 14, 0, tzinfo=utc),
    ]

    with pytest.raises(ValueError):
        next_occurrence("* * * * *", datetime(2024, 1, 1, 0, 0))
    with pytest.raises(ValueError):
        matches_cron("* * * * *", datetime(2024, 1, 1, 0, 0))
