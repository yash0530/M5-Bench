"""Stub interface for Vixie 5-field cron parser and zoneinfo DST scheduler."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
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


def parse_cron(expr: str) -> CronSchedule:
    """Parse a 5-field Vixie cron expression or standard @macro."""
    raise NotImplementedError("parse_cron is not yet implemented")


def next_occurrence(
    expr: str | CronSchedule,
    after: datetime,
    tz: str | ZoneInfo = "UTC",
    *,
    inclusive: bool = False,
    max_years: int = 8,
) -> datetime:
    """Return the next matching timezone-aware occurrence in tz."""
    raise NotImplementedError("next_occurrence is not yet implemented")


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
    raise NotImplementedError("iter_occurrences is not yet implemented")


def matches_cron(
    expr: str | CronSchedule,
    dt: datetime,
    tz: str | ZoneInfo | None = None,
) -> bool:
    """Return True if dt matches the cron schedule as a valid non-deduplicated instant."""
    raise NotImplementedError("matches_cron is not yet implemented")
