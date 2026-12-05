# Clearing-Rail Holiday Calendar & Cutoff Specification

**Status:** Normative  
**Applies to:** `src/meridian_fx/calendar.py`, `specs/currencies.json`, `specs/holiday_calendars.json`

## 1. Currency Clearing Calendars

Each currency in `specs/currencies.json` specifies:
- `clearing_rail`: e.g. `"FEDWIRE"`, `"TARGET2"`, `"BOJ_NET"`, `"CHAPS"`, `"BHD_RTGS"`
- `weekend_days`: tuple of ISO weekday integers (`1=Mon ... 7=Sun`) that are non-settlement days:
  - Standard rails (`USD`, `EUR`, `GBP`, `JPY`, `CHF`): `[6, 7]` (Saturday, Sunday)
  - Gulf rails (`BHD`, `KWD`, `SAR`): `[5, 6]` (Friday, Saturday; Sunday is a business day!)
- `cutoff_utc`: `"HH:MM"` UTC daily settlement cutoff for same-day (`T+0`) value.
- `holidays`: list of `"YYYY-MM-DD"` ISO dates in `specs/holiday_calendars.json` under `clearing_rail`.

## 2. Single-Hop Settlement Date Resolution

Given a hop `(source_ccy, dest_ccy)` arriving for execution at `(earliest_date: date, current_ts_utc: int)`:
Let `exec_ts_date` be the UTC `date` of `current_ts_utc`, and `exec_hhmm` be `(hour, minute)` in UTC of `current_ts_utc`.

1. **Candidate execution date `D`**:
   - Start with `D = max(earliest_date, exec_ts_date)`.
   - If `D > exec_ts_date` (meaning this hop was pushed to a future day by an earlier hop's settlement!), the effective time-of-day on `D` is start-of-day `(00, 00)` UTC (cutoffs on future days have not yet elapsed).
   - If `D == exec_ts_date`, effective time-of-day is `exec_hhmm`.
2. **Same-Day Eligibility on `D`**:
   A date `D` can settle `T+0` for `(source_ccy, dest_ccy)` if and only if ALL hold:
   - `D` is a business day for `source_ccy` (not in `src.weekend_days` and not in `holidays[src.clearing_rail]`).
   - `D` is a business day for `dest_ccy` (not in `dst.weekend_days` and not in `holidays[dst.clearing_rail]`).
   - Effective time-of-day `(hh, mm)` is **at or before** `min(src.cutoff_utc, dst.cutoff_utc)` (**inclusive** `<=`, so exact `16:30` at a `16:30` cutoff still settles on `D`!).
3. **Roll-Forward Rule**:
   - If any condition in (2) fails on `D`, advance `D` by 1 calendar day (`D += timedelta(days=1)`), resetting effective time-of-day to `(00, 00)`, and repeat until the first common business day for **both** `source_ccy` and `dest_ccy` is found!
4. **Additional Edge Value-Date Lag**:
   - Some corridors carry `edge.settlement_lag_days` (`0` for CLS/RTGS same-day, `1` for `T+1`, `2` for `T+2`).
   - After finding the valid execution business day `D_exec`, advance `settlement_date` by `edge.settlement_lag_days` **common business days** (skipping weekends/holidays of BOTH `source_ccy` and `dest_ccy` at each step).

## 3. Multi-Hop Causal Settlement & SLA Days

For a route `[hop_1, hop_2, ..., hop_k]` starting at request timestamp `req_ts_utc` (on `req_date = utc_date(req_ts_utc)`):
- `hop_1` starts with `earliest_date = req_date` and `current_ts_utc = req_ts_utc`.
- `hop_{i+1}` starts with `earliest_date = hop_i.settlement_date` (causality: you cannot deliver funds in leg `i+1` before leg `i` settles!).
- `total_settlement_days = (hop_k.settlement_date - req_date).days` (calendar days from request UTC date to final delivery date).
- If `request.max_settlement_days is not None` and `total_settlement_days > request.max_settlement_days`, the route violates the SLA and MUST be discarded!

## 4. Common Edge Cases & Invariants

1. **Exact Cutoff Boundary (`hh:mm == min(src_cutoff, dst_cutoff)`)**:
   - Suppose `USD` (`21:00`) -> `EUR` (`16:30`) executes at `2026-06-15T16:30:00Z`.
   - `effective_hhmm = (16, 30)`, `min_cutoff = (16, 30)`. Since `(16, 30) <= (16, 30)` is `True`, the hop executes `T+0` on `2026-06-15`!
   - At `2026-06-15T16:31:00Z`, `(16, 31) > (16, 30)` -> rolls forward to `2026-06-16`.
2. **Same-Day Causal Rollover Reset**:
   - Suppose `hop_1` (`USD -> GBP`) executes on `2026-06-15T07:00:00Z` with `settlement_lag_days = 1`, settling on `2026-06-16`.
   - `hop_2` (`GBP -> JPY`, `BOJ_NET` cutoff `06:00`) receives `earliest_date = 2026-06-16`.
   - Because `2026-06-16 > ts_date (2026-06-15)`, `hop_2`'s `effective_hhmm` resets to `(00, 00)`, which IS `<= (06, 00)` on `2026-06-16`! Therefore `hop_2` settles on `2026-06-16` rather than falsely rolling to `2026-06-17`!
3. **Both-Rail Business Days for Lag Stepping**:
   - When `edge.settlement_lag_days > 0`, each lag day MUST advance until a date that is a valid business day on **both** `src_spec` AND `dst_spec` rails (e.g., `BHD -> USD` with `lag=1` executed on Thursday `2026-06-18` skips Friday `2026-06-19` [BHD weekend + FEDWIRE Juneteenth], Saturday `2026-06-20` [both weekend], Sunday `2026-06-21` [FEDWIRE weekend], settling Monday `2026-06-22`).
