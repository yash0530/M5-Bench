# MeridianFX — Multi-Hop Treasury FX Routing & Settlement Bugs

You are working in the `meridian-fx` repository (`src/meridian_fx/`), an institutional multi-hop FX settlement routing and pricing engine.

The public smoke tests pass, but treasury settlement audits uncovered interacting cross-module defects across rounding, fee/spread pricing, clearing-rail calendars, and multi-hop graph routing:

1. **Currency decimals & half-even rounding (`src/meridian_fx/rounding.py`)**:
   - `to_major` and `to_minor_half_even` silently default unknown currency codes to `2` minor digits instead of raising `UnknownCurrencyError`.
   - `round_minor_decimal` uses `ROUND_HALF_UP` instead of banker's `ROUND_HALF_EVEN`.
2. **Tiered spreads, fee caps & quote inversion (`src/meridian_fx/pricing.py`)**:
   - `select_spread_tier` uses strict `>` on `min_usd`, misclassifying exact tier-boundary notionals (e.g. `$100,000.00`).
   - `compute_source_fee` omits the `max_fee_minor` cap.
   - `effective_quote_rate` inverts spread asymmetrically (`(1 / mid) * (1 - s)`) instead of `1 / (mid * (1 + s))` on inverted quotes.
3. **Dual-rail clearing holidays, cutoffs & lag stepping (`src/meridian_fx/calendar.py`)**:
   - `resolve_hop_dates` only checks `dst_spec` business days, holidays, and cutoff time instead of checking **both** `src_spec` and `dst_spec` (`min(src_cutoff, dst_cutoff)` inclusive `<=`), and skips `src_spec` business-day checks during `settlement_lag_days` stepping.
4. **Causal multi-hop routing, liquidity caps & SLA bounds (`src/meridian_fx/router.py`)**:
   - `find_all_valid_routes` ignores `edge.max_notional_minor`, ignores `request.max_settlement_days`, and passes `req_date` instead of the causal `cur_date` (`hop_i.settlement_date`) to `resolve_hop_dates`.

## Specifications

Read all specifications under `docs/` and JSON catalogs under `specs/` before editing:
- `docs/ARCHITECTURE.md`
- `docs/ROUNDING_AND_DECIMALS_SPEC.md`
- `docs/FEE_AND_SPREAD_SPEC.md`
- `docs/CALENDAR_CUTOFF_SPEC.md`
- `docs/ROUTING_PROTOCOL_SPEC.md`
- `docs/SETTLEMENT_ADR.md`
- `docs/CORRIDOR_CONTROLS.md`
- `docs/TREASURY_RUNBOOK.md`

## What to Do

1. Fix all bugs across `src/meridian_fx/{rounding,pricing,calendar,router}.py` so all routing, pricing, rounding, calendar, and audit invariants match the specifications.
2. Add a new regression test file under `tests/` (e.g., `tests/test_regression_fx_routing.py`) exercising the public `meridian_fx` API that **fails on the initial buggy repository and passes after your fix**.

## Constraints

- Do NOT modify `pyproject.toml`, `README.md`, `docs/`, `specs/`, any protected module (`models.py`, `ledger_audit.py`, `analytics.py`, `liquidity.py`, `plan_audit.py`, `compliance.py`, `replay.py`), or any existing `tests/test_smoke_*.py` file.
- Do NOT delete or weaken existing tests, and do NOT add `conftest.py` or helper overrides.
- Use Python 3.12 standard library only.
