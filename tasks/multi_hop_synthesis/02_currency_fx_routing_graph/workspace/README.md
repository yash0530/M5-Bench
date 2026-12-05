# MeridianFX

**MeridianFX** is a deterministic multi-hop treasury FX routing and settlement engine. Given live corridor quotes, currency decimal definitions, tiered volume spreads, corridor fee schedules, and real-time clearing-rail holiday/cutoff calendars, it selects the exact highest-deliverable settlement path within SLA bounds and issues a signed settlement voucher.

## Repository Layout

```text
docs/
  ARCHITECTURE.md               Pipeline architecture and module contracts
  ROUNDING_AND_DECIMALS_SPEC.md Decimal precision, currency minor units, per-hop ROUND_HALF_EVEN
  FEE_AND_SPREAD_SPEC.md        Tiered USD notional spreads, bid/ask inversion, fee caps
  CALENDAR_CUTOFF_SPEC.md       Clearing-rail business days, cutoffs, causal hop dates
  ROUTING_PROTOCOL_SPEC.md      Exact multi-hop path search, liquidity caps, SLA filtering
  SETTLEMENT_ADR.md             ADR-009: Deterministic tie-breaking & voucher integrity
specs/
  currencies.json               ISO-4217 minor digits, clearing rails, cutoffs, weekend conventions
  fee_schedules.json            Notional spread tiers and corridor fixed/bps fee parameters
  holiday_calendars.json        2026 clearing-rail settlement holidays
src/meridian_fx/
  models.py                     [protected] Immutable quotes, routes, legs, and voucher models
  errors.py                     Domain exceptions
  ledger_audit.py               [protected] Canonical settlement voucher digest & audit serializer
  loader.py                     JSON spec loaders
  rounding.py                   Currency minor-unit Decimal & half-even rounding helpers
  pricing.py                    Tiered spread, fee clamp, and single-hop quote simulator
  calendar.py                   Clearing-rail business day, cutoff, and causal date solver
  router.py                     Exact bounded-hop FX settlement path optimizer
tests/
  test_smoke_rounding.py        [protected] Basic minor-unit rounding smoke tests
  test_smoke_calendar.py        [protected] Basic clearing-rail calendar smoke tests
  test_smoke_router.py          [protected] Basic direct/2-hop routing smoke tests
```

## Running Tests

```bash
pytest -q
```
