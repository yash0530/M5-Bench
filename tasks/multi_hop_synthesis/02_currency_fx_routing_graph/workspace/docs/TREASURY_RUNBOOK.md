# Treasury Operations & Settlement Diagnostics Runbook

This runbook documents how treasury desk engineers verify FX quotes, diagnose cutoff rollovers, and audit multi-hop settlement differences.

## 1. Worked Multi-Hop Settlement Scenarios

### Scenario A: `USD -> EUR -> JPY` vs Direct `USD -> JPY`

1. Request: Convert `100_000_00` (`$100,000.00 USD`) to `JPY` at `2026-06-15T15:30:00Z` (`max_hops=3`, `max_settlement_days=2`).
2. Step 1 (`rounding` + `pricing` on `USD -> EUR`):
   - USD notional is `$100,000.00`, which hits the **inclusive** `institutional` spread tier (`>= 100_000` USD -> `2.0 bps`, NOT `8.0 bps` corporate!).
   - Deduct `USD->EUR` source fee (fixed + bps, clamped to `[min_fee, max_fee]`) in `USD` cents.
   - Apply spread and convert to `EUR`, immediately rounding to integer `EUR` cents via `ROUND_HALF_EVEN`.
3. Step 2 (`calendar` on `USD -> EUR`):
   - `USD` (`FEDWIRE`, cutoff `21:00`) and `EUR` (`TARGET2`, cutoff `16:30`).
   - `15:30 <= 16:30` and `2026-06-15` is a business day for both -> `exec_date = 2026-06-15`, `settlement_date = 2026-06-15` (`T+0`).
4. Step 3 (`pricing` + `calendar` on `EUR -> JPY`):
   - `JPY` (`BOJ_NET`) has `cutoff_utc = "06:00"` and `minor_digits = 0`!
   - Since `15:30 > 06:00` on `2026-06-15`, the `EUR -> JPY` leg rolls forward to `2026-06-16` (`exec_date = 2026-06-16`, `settlement_date = 2026-06-16`).
   - `JPY` amount is quantized to `0` decimal places (`ROUND_HALF_EVEN`), returning exact integer yen!

### Scenario B: Gulf Clearing Calendar (`BHD` / `KWD` Sun–Thu vs `USD` / `EUR` Mon–Fri)

- On Friday `2026-06-19`: `BHD_RTGS` is closed (`weekend_days = [5, 6]`, Fri/Sat), while `FEDWIRE` (`USD`) is open until `21:00` (unless it is Juneteenth holiday!).
-Wait: `2026-06-19` IS Juneteenth on `FEDWIRE` (`specs/holiday_calendars.json`)!
- On Sunday `2026-06-21`: `BHD_RTGS` is open, while `FEDWIRE` is closed (`weekend_days = [6, 7]`).
- Therefore, a `BHD -> USD` leg initiated on Friday `2026-06-19` cannot settle on Friday (BHD closed + USD Juneteenth), cannot settle on Saturday (both closed), cannot settle on Sunday (`USD` closed), and rolls to Monday `2026-06-22` (first common business day)!

### Scenario C: Inverted Quote Spread Inversion

- Suppose market quotes `USD/JPY = 150.00` (`is_inverted=True` when routing `JPY -> USD`) with `spread_bps = 10` (`s = 0.001`).
- Spec requires `effective_rate = 1 / (150.00 * (1 + 0.001)) = 1 / 150.15`, NOT `(1 / 150.00) * (1 - 0.001) = 0.999 / 150.00`.
- Across `1,500,000,000 JPY` (`~$10M`), the difference is `$9.99 USD` (`999` cents)!

## 2. Diagnostic Checklist for Route Discrepancies

When a `RoutePlan` returned by `find_best_route()` differs from treasury expectations, verify each hop in order:

1. **Currency Registry & Minor Units (`rounding.py`)**:
   - Confirm `to_major` and `to_minor_half_even` raise `UnknownCurrencyError` on unknown ISO codes rather than assuming 2 decimal places.
   - Verify `ROUND_HALF_EVEN` (not `ROUND_HALF_UP`) at `.5` minor-unit boundaries on every hop, and confirm zero `float` values appear in `HopExecution` calculations.
2. **Tiered Spread Boundary & Fee Cap (`pricing.py`)**:
   - Confirm `notional_usd` uses the USD-equivalent major notional of the **gross source amount** for that hop (`to_major(gross_source_minor, source_ccy) * src_spec.usd_per_unit`).
   - Confirm `tier.min_usd <= notional_usd` (inclusive lower bound!) and `notional_usd < tier.max_usd` (exclusive upper bound).
   - Confirm source fee is computed in `source_ccy` minor units BEFORE conversion, clamped to `[min_fee_minor, max_fee_minor]` when `max_fee_minor is not None`.
3. **Dual-Rail Cutoff & Holiday Rolling (`calendar.py`)**:
   - Confirm `is_business_day` holds for **both** `source_ccy` AND `dest_ccy` on `exec_date` AND on every `settlement_lag_days` advance step.
   - Confirm `effective_hhmm <= min(src_cutoff, dst_cutoff)` (inclusive at exact cutoff minute!).
   - Confirm causal rollover: when `hop_i` settles on `D_i > req_date`, `hop_{i+1}` receives `earliest_date = D_i` and resets `effective_hhmm` to `(00, 00)` on `D_i`.
4. **Graph Constraints & Tie-Breaking (`router.py`)**:
   - Confirm `current_minor <= edge.max_notional_minor` is enforced at **every** hop (note: intermediate hop notional is `hop_{i-1}.dest_minor`, not the original `request.gross_source_minor`!).
   - Confirm `total_settlement_days <= request.max_settlement_days` filters out late routes even if they offer higher `dest_minor`.
   - Confirm tie-breaking strictly evaluates `(-dest_minor, total_settlement_days, len(legs), currency_path)`.

## 3. Worked Multi-Hop Tie-Break & Voucher Verification Example

Consider three competing 2-hop paths converting `500_000_00` (`$500,000.00 USD`) to `JPY` on `2026-06-15T04:00:00Z` with identical effective yield `75_100_000 JPY`:
- Path 1: `USD -> GBP -> JPY` where `GBP -> JPY` carries `settlement_lag_days = 1` (`total_settlement_days = 1`).
- Path 2: `USD -> EUR -> JPY` where both legs are `T+0` (`total_settlement_days = 0`, `len(legs) = 2`).
- Path 3: `USD -> CHF -> JPY` where both legs are `T+0` (`total_settlement_days = 0`, `len(legs) = 2`).
Under `SETTLEMENT_ADR.md`:
1. Path 1 loses immediately on `total_settlement_days` (`1 > 0`).
2. Between Path 2 (`("USD", "EUR", "JPY")`) and Path 3 (`("USD", "CHF", "JPY")`), both have equal `dest_minor`, `total_settlement_days = 0`, and `len(legs) = 2`.
3. Lexicographical tuple comparison selects `("USD", "CHF", "JPY")` over `("USD", "EUR", "JPY")` because `"CHF" < "EUR"`.
4. `issue_voucher(req, plan)` hashes every `HopExecution` field deterministically; replaying via `replay.replay_and_verify_voucher()` confirms `voucher.voucher_digest` matches across repeated runs.
