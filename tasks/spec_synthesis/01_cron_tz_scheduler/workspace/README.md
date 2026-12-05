# crontz

Standard 5-field Vixie cron parser and `zoneinfo` timezone-aware occurrence
scheduler.

## Exceptions & Data Model

* `class CronParseError(ValueError)` — raised for invalid cron expressions,
  unsupported macros, out-of-range fields, invalid ranges (`start > end`), or
  non-positive step values.
* `class NoOccurrenceError(ValueError)` — raised by `next_occurrence` when no
  matching occurrence exists within `max_years` (e.g. `0 0 31 2 *`).
* `@dataclass(frozen=True) class CronSchedule`:
  * `expression: str`
  * `minutes: frozenset[int]` (`0..59`)
  * `hours: frozenset[int]` (`0..23`)
  * `days_of_month: frozenset[int]` (`1..31`)
  * `months: frozenset[int]` (`1..12`)
  * `days_of_week: frozenset[int]` (`0..6`, where `0 = Sunday`, ..., `6 = Saturday`)
  * `dom_restricted: bool` (`True` iff the raw DOM field is not `"*"`)
  * `dow_restricted: bool` (`True` iff the raw DOW field is not `"*"`)

## Cron Expression Specification (`parse_cron(expr: str) -> CronSchedule`)

1. **Macros** (case-insensitive, surrounding whitespace stripped):
   * `@yearly`, `@annually` -> `"0 0 1 1 *"`
   * `@monthly` -> `"0 0 1 * *"`
   * `@weekly` -> `"0 0 * * 0"`
   * `@daily`, `@midnight` -> `"0 0 * * *"`
   * `@hourly` -> `"0 * * * *"`
   * Any other `@...` macro raises `CronParseError`.
2. **5-field layout**: `<minute> <hour> <dom> <month> <dow>` split on ASCII
   whitespace; anything other than 5 fields raises `CronParseError`.
3. **Field items** (comma-separated, no empty items):
   * `*` — all values in `[min_val, max_val]`
   * `*/S` — values `min_val, min_val + S, ...` up to `max_val`
   * `N` — single value `{N}`
   * `N/S` — stepped range from `N` to `max_val` with step `S`
   * `A-B` or `A-B/S` — stepped range from `A` to `B` inclusive (`A <= B`),
     with step `S` (default `1`). Step `S` must be an integer `>= 1`.
4. **Named values** (case-insensitive):
   * Month (`1..12`): `JAN`, `FEB`, `MAR`, `APR`, `MAY`, `JUN`, `JUL`, `AUG`,
     `SEP`, `OCT`, `NOV`, `DEC`.
   * Day of week (`0..6`, Sunday=`0`): `SUN`, `MON`, `TUE`, `WED`, `THU`,
     `FRI`, `SAT`. Numeric `0` and `7` both mean Sunday (`0`).
   * In a DOW range `A-B`: if `B` is `SUN` and `A` is not `SUN` (`0`), treat
     `B` as `7` so `MON-SUN` (`1-7`) and `FRI-SUN` (`5-7`) succeed and normalize
     `7` -> `0`. Numeric `5-7` also normalizes `7` -> `0`. Any range with
     `A > B` (e.g. `7-1` or `FRI-MON`) raises `CronParseError`.
5. **DOM / DOW OR-Semantics**:
   * `dom_restricted = (raw_dom != "*")`
   * `dow_restricted = (raw_dow != "*")`
   * A calendar date `(year, month, day)` matches day constraints iff:
     * neither is restricted: always `True`;
     * only `dom_restricted`: `day in days_of_month`;
     * only `dow_restricted`: `cron_dow in days_of_week`;
     * both restricted: `(day in days_of_month) or (cron_dow in days_of_week)`.

## Timezone & DST Semantics

* `next_occurrence(expr: str | CronSchedule, after: datetime, tz: str | ZoneInfo = "UTC", *, inclusive: bool = False, max_years: int = 8) -> datetime`
  * `after` must be timezone-aware (`after.tzinfo is not None`), else raise `ValueError`.
  * `tz` may be an IANA timezone name (`str`) or `ZoneInfo`.
  * Returns the earliest matching `datetime` in `ZoneInfo` `tz` (with
    `second=0, microsecond=0`) whose UTC instant is `>= after` (if `inclusive=True`)
    or `> after` (if `inclusive=False`).
  * **Spring-forward gaps**: if a wall-clock time `(Y, M, D, h, m)` does not
    exist in `tz` (e.g. `02:30` on spring-forward day in `America/New_York`),
    it does **not** fire and is skipped.
  * **Fall-back folds**: if a wall-clock time `(Y, M, D, h, m)` occurs twice
    in `tz` (e.g. `01:30` on fall-back day in `America/New_York`), it fires
    **once** at its first occurrence (`fold=0`); the second pass (`fold=1`) is
    deduplicated and skipped.
  * **Search horizon**: searches through `after_local.year + max_years`
    (inclusive of Dec 31 of that year, so `max_years=8` covers `2096-02-29` ->
    `2104-02-29`). Raises `NoOccurrenceError` if no occurrence exists.

* `iter_occurrences(expr: str | CronSchedule, after: datetime, tz: str | ZoneInfo = "UTC", *, count: int | None = None, until: datetime | None = None, inclusive: bool = False, max_years: int = 8) -> Iterator[datetime]`
  * Lazily yields successive occurrences using `next_occurrence`.
  * Stops cleanly when `count` items have been yielded, when the next
    occurrence would have UTC instant `> until` (if `until` is given; must be
    timezone-aware else `ValueError`), or when `NoOccurrenceError` is reached.

* `matches_cron(expr: str | CronSchedule, dt: datetime, tz: str | ZoneInfo | None = None) -> bool`
  * `dt` must be timezone-aware (else `ValueError`).
  * Converts `dt` to `tz` if `tz` is provided, else inspects `dt` in its own `tzinfo`.
  * Returns `True` iff `(month, day, hour, minute)` satisfies the schedule, the
    wall-clock time exists in that timezone (not a spring-forward gap), and it
    is not a deduplicated `fold=1` pass of a fall-back fold.
