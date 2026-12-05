# Corridor Controls, CLS Settlement Rules & Half-Even Tie Tables

This reference manual documents regulatory settlement controls and exact numerical tie-resolution behavior audited across `rounding.py`, `pricing.py`, `calendar.py`, and `router.py`.

## 1. Per-Hop `ROUND_HALF_EVEN` Boundary Reference Table

Under `ROUND_HALF_EVEN` (IEEE / ISO-4217 banker's rounding), exact `.5` minor-unit midpoints round toward the nearest **even** integer minor unit.

| Currency | `minor_digits` | Raw Major Value | Scaled Minor | `ROUND_HALF_EVEN` | `ROUND_HALF_UP` (Buggy) | Difference |
|---|---:|---|---:|---:|---:|---|
| `USD` | 2 | `100.005` | `10000.5` | `10000` | `10001` | `-1` cent |
| `USD` | 2 | `100.015` | `10001.5` | `10002` | `10002` | `0` |
| `USD` | 2 | `100.025` | `10002.5` | `10002` | `10003` | `-1` cent |
| `EUR` | 2 | `45.125` | `4512.5` | `4512` | `4513` | `-1` cent |
| `JPY` | 0 | `1500.5` | `1500.5` | `1500` | `1501` | `-1` yen |
| `JPY` | 0 | `1501.5` | `1501.5` | `1502` | `1502` | `0` |
| `BHD` | 3 | `12.0005` | `12000.5` | `12000` | `12001` | `-1` fils |
| `BHD` | 3 | `12.0015` | `12001.5` | `12002` | `12002` | `0` |
| `KWD` | 3 | `8.0045` | `8004.5` | `8004` | `8005` | `-1` fils |

### 1.1 Compounding Effect Across Multi-Hop Chains

Because each hop rounds immediately to integer minor units before feeding the next hop:
- Consider a 3-hop chain `USD -> EUR -> GBP -> JPY`:
  - Hop 1 rounds to `EUR` integer cents.
  - Hop 2 reads `eur_minor` as an exact integer, deducts `EUR->GBP` source fee, applies spread, and rounds to `GBP` integer pence.
  - Hop 3 reads `gbp_minor` as an exact integer, deducts `GBP->JPY` source fee, applies spread, and rounds to integer `JPY`.
- Floating-point arithmetic (`float(1.0850)` = `1.084999999999999964...`) or carrying unrounded `Decimal` fractions across hops causes silent drift on exact midpoints!

## 2. Clearing-Rail Cutoff & Holiday Overlap Matrix

| Corridor | `src` Rail (`cutoff`, weekend) | `dst` Rail (`cutoff`, weekend) | Effective `T+0` Cutoff | Same-Day Settlement Condition |
|---|---|---|---|---|
| `USD -> EUR` | `FEDWIRE` (`21:00`, Sat/Sun) | `TARGET2` (`16:30`, Sat/Sun) | `16:30` UTC | Mon–Fri business day on both rails & `hh:mm <= 16:30` |
| `EUR -> JPY` | `TARGET2` (`16:30`, Sat/Sun) | `BOJ_NET` (`06:00`, Sat/Sun) | `06:00` UTC | Mon–Fri business day on both rails & `hh:mm <= 06:00` |
| `BHD -> USD` | `BHD_RTGS` (`11:30`, Fri/Sat) | `FEDWIRE` (`21:00`, Sat/Sun) | `11:30` UTC | Mon–Thu only (Fri closed in Bahrain; Sat closed both; Sun closed in US!) |
| `BHD -> KWD` | `BHD_RTGS` (`11:30`, Fri/Sat) | `KWD_RTGS` (`11:00`, Fri/Sat) | `11:00` UTC | Sun–Thu business day on both Gulf rails & `hh:mm <= 11:00` |
| `GBP -> JPY` | `CHAPS` (`16:55`, Sat/Sun) | `BOJ_NET` (`06:00`, Sat/Sun) | `06:00` UTC | Plus `settlement_lag_days` common business days |

## 3. Causal Settlement Example (`USD -> EUR -> GBP -> JPY`)

Suppose a request arrives on Monday `2026-06-15` at `05:45` UTC (`max_settlement_days = 2`):
1. `USD -> EUR` (`lag=0`): `05:45 <= min(21:00, 16:30) = 16:30` -> executes `2026-06-15`, settles `2026-06-15`.
2. `EUR -> GBP` (`lag=0`): `earliest_date = 2026-06-15`, `05:45 <= min(16:30, 16:55) = 16:30` -> executes `2026-06-15`, settles `2026-06-15`.
3. `GBP -> JPY` (`lag=1`): `earliest_date = 2026-06-15`, `05:45 <= min(16:55, 06:00) = 06:00` -> executes `2026-06-15`, plus `1` common business day (`2026-06-16`) -> settles `2026-06-16` (`total_settlement_days = 1`).
4. Now suppose instead `USD -> EUR` had `settlement_lag_days = 1`:
   - `USD -> EUR` settles `2026-06-16`.
   - `EUR -> GBP` inherits `earliest_date = 2026-06-16` (start of day `00:00` UTC, because `2026-06-16 > 2026-06-15`), settles `2026-06-16`.
   - `GBP -> JPY` (`lag=1`) starts `2026-06-16` (`00:00 <= 06:00`), settles `2026-06-17` (`total_settlement_days = 2`).
   - If the request arrived on `2026-06-18` (Thursday) and `USD` has Juneteenth on Friday `2026-06-19`:
     - Wait: `USD -> EUR` settles `2026-06-18`.
     - `EUR -> GBP` (`lag=0`) settles `2026-06-18`.
     - `GBP -> JPY` (`lag=1`) settles `2026-06-19` (`CHAPS` and `BOJ_NET` are BOTH open on `2026-06-19` even though `FEDWIRE` is closed!).
     - Whereas `USD -> JPY` (`lag=1`) executed on `2026-06-18`: `2026-06-19` is a `FEDWIRE` holiday, `2026-06-20`/`21` is Sat/Sun, so `USD -> JPY` (`lag=1`) rolls all the way to Monday `2026-06-22` (`total_settlement_days = 4`)!
     - Notice how a buggy `calendar.py` that only checks `dst_spec` (`BOJ_NET`) holidays when advancing `settlement_lag_days` would wrongly say `USD -> JPY` (`lag=1`) settles on `2026-06-19`!

## 4. Direct vs Inverted Quote Reference Check

| Pair | Market Quote | `source_ccy -> dest_ccy` | `is_inverted` | Spread `s = 0.0008` (`8 bps`) | Effective Rate Formula |
|---|---|---|---|---|---|
| `EUR/USD` | `1.0850` | `EUR -> USD` | `False` | `0.0008` | `1.0850 * (1 - 0.0008) = 1.084132` |
| `USD/JPY` | `149.85` | `USD -> JPY` | `False` | `0.0008` | `149.85 * (1 - 0.0008) = 149.73012` |
| `USD/JPY` | `149.85` | `JPY -> USD` | `True` | `0.0008` | `1 / (149.85 * (1 + 0.0008)) = 1 / 149.96988` |
| `USD/CHF` | `0.8925` | `USD -> CHF` | `False` | `0.0002` | `0.8925 * (1 - 0.0002) = 0.8923215` |
| `USD/CHF` | `0.8925` | `CHF -> USD` | `True` | `0.0002` | `1 / (0.8925 * (1 + 0.0002)) = 1 / 0.8926785` |
| `EUR/CHF` | `0.9685` | `CHF -> EUR` | `True` | `0.0002` | `1 / (0.9685 * (1 + 0.0002)) = 1 / 0.9686937` |
