"""Public smoke tests for crontz."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from crontz import iter_occurrences, next_occurrence, parse_cron


def test_smoke_parse_and_next():
    sched = parse_cron("30 9 * * 1-5")
    assert 30 in sched.minutes
    assert 9 in sched.hours
    assert not sched.dom_restricted
    assert sched.dow_restricted

    # Friday 2024-06-07 10:00 UTC -> next weekday is Monday 2024-06-10 09:30 UTC
    after = datetime(2024, 6, 7, 10, 0, tzinfo=timezone.utc)
    nxt = next_occurrence(sched, after, "UTC")
    assert nxt == datetime(2024, 6, 10, 9, 30, tzinfo=ZoneInfo("UTC"))


def test_smoke_iter_hourly():
    after = datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc)
    occ = list(iter_occurrences("@hourly", after, "UTC", count=3))
    assert occ == [
        datetime(2024, 1, 1, 1, 0, tzinfo=ZoneInfo("UTC")),
        datetime(2024, 1, 1, 2, 0, tzinfo=ZoneInfo("UTC")),
        datetime(2024, 1, 1, 3, 0, tzinfo=ZoneInfo("UTC")),
    ]
