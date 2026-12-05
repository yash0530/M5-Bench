# crontz — 5-Field Cron & ZoneInfo DST Scheduler

You are working in the `crontz` repository (current directory), a greenfield
Python library for parsing standard 5-field Vixie cron expressions and
computing exact next occurrences using Python 3.12's `zoneinfo`.

## Task

Read `README.md` for the complete specification of `CronSchedule`,
`CronParseError`, `NoOccurrenceError`, `parse_cron`, `next_occurrence`,
`iter_occurrences`, and `matches_cron`.

Currently `src/crontz/scheduler.py` contains only typed stubs raising
`NotImplementedError`. Implement the full engine in Python 3.12 stdlib only,
paying careful attention to:

1. **5-field syntax & macros**: `@yearly`, `@annually`, `@monthly`, `@weekly`,
   `@daily`, `@midnight`, `@hourly`, numeric/named months (`JAN`–`DEC`),
   numeric/named weekdays (`SUN`–`SAT`, `0` and `7` as Sunday, `MON-SUN`),
   ranges, steps, and strict validation (`CronParseError`).
2. **Vixie DOM/DOW OR-semantics**: when both DOM and DOW are restricted
   (neither raw field is `*`), a day matches if **either** DOM or DOW matches;
   when only one is restricted, only the restricted field is enforced.
3. **Leap-year & horizon efficiency**: fast calendar stepping without
   minute-by-minute brute force over multi-year gaps such as `Feb 29` across
   non-leap century years (`2096` -> `2104`).
4. **DST spring-forward & fall-back semantics**:
   - Skipped wall-clock times during spring-forward gaps must NOT fire.
   - Ambiguous repeated wall-clock times during fall-back folds fire **once**
     on `fold=0` only; the `fold=1` pass is deduplicated.

## What to do

1. Implement `src/crontz/scheduler.py` (using Python 3.12 stdlib only).
2. Add a regression test file under `tests/` (e.g., `tests/test_regression.py`)
   that **fails on the initial skeleton** and **passes with your implementation**,
   exercising the public `crontz` API only.

## Constraints

- Do not modify `pyproject.toml`, `README.md`, or `tests/test_smoke.py`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
