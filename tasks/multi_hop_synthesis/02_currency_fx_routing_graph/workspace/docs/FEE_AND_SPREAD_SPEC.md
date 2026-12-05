# Fee Schedules and Tiered Spread Specification

**Status:** Normative  
**Applies to:** `src/meridian_fx/pricing.py`, `specs/fee_schedules.json`

## 1. Source-Currency Fee Deduction (Pre-Conversion)

Each corridor `(base, quote)` or default schedule defines a `FeeRule`:
- `fixed_fee_minor: int` (in `source_ccy` minor units)
- `fee_bps: Decimal` (basis points of `gross_source_minor`, where `1 bps = 0.0001`)
- `min_fee_minor: int` (floor in `source_ccy` minor units)
- `max_fee_minor: int | None` (cap in `source_ccy` minor units, if non-`None`)

Exact calculation for `gross_source_minor: int`:
1. `pct_fee = Decimal(gross_source_minor) * rule.fee_bps / Decimal("10000")`
2. `raw_fee_minor = round_minor_decimal(Decimal(rule.fixed_fee_minor) + pct_fee)` (`ROUND_HALF_EVEN`)
3. Clamp:
   - `fee_minor = max(raw_fee_minor, rule.min_fee_minor)`
   - If `rule.max_fee_minor is not None`: `fee_minor = min(fee_minor, rule.max_fee_minor)`
4. `net_source_minor = gross_source_minor - fee_minor`.
   - If `net_source_minor <= 0`, the edge is unusable for this notional (return `None` or raise `InsufficientNotionalError` when quoted directly).

## 2. USD-Equivalent Notional & Tiered Spread Selection

Spread tiers in `specs/fee_schedules.json` depend on the **USD-equivalent major notional** of `gross_source_minor`:
- Given `usd_per_unit[source_ccy]: Decimal` (e.g. `1 EUR = 1.08 USD`, `1 JPY = 0.0067 USD`, `1 BHD = 2.6525 USD`):
  `notional_usd = to_major(gross_source_minor, source_ccy) * usd_per_unit[source_ccy]`
- Tier matching rule (**lower-bound inclusive, upper-bound exclusive**):
  A tier with `min_usd` and `max_usd` (`None` means unbounded) matches iff:
  `tier.min_usd <= notional_usd` AND (`tier.max_usd is None` OR `notional_usd < tier.max_usd`).
  For example, `notional_usd == Decimal("100000")` selects the `100_000..1_000_000` institutional tier, NOT the `10_000..100_000` corporate tier!

## 3. Directional Spread Application & Quote Inversion

Let a `QuoteEdge(source_ccy, dest_ccy, mid_rate, is_inverted, ...)` define the mid-market conversion from `source_ccy` to `dest_ccy`:

- **Direct quote (`is_inverted=False`)**: `mid_rate` is `dest_major / source_major` (e.g. `EUR -> USD`, `mid_rate = 1.0850`).
  - Customer receives less due to spread `s = spread_bps / Decimal("10000")`:
  - `effective_rate = mid_rate * (Decimal("1") - s)`
- **Inverted quote (`is_inverted=True`)**: `raw_pair_mid` is quoted in reverse (`source_major / dest_major`, stored in `QuoteEdge.mid_rate` as the forward quote rate `raw_pair_mid` to invert — wait: let's be crystal clear!):
  - In `QuoteEdge`, `mid_rate` is ALWAYS the **quoted market mid** of the underlying pair:
    - When `is_inverted=False`, `mid_rate` is `dest_per_source` -> `effective_rate = mid_rate * (Decimal("1") - s)`.
    - When `is_inverted=True`, `mid_rate` is `source_per_dest` (e.g., `USD/JPY = 150.00` used for a `JPY -> USD` leg!), so the dealer adds spread to `source_per_dest` BEFORE inverting:
      `effective_rate = Decimal("1") / (mid_rate * (Decimal("1") + s))`!
  - Notice why `effective_rate = (Decimal("1") / mid_rate) * (Decimal("1") - s)` differs from `Decimal("1") / (mid_rate * (Decimal("1") + s))` by $s^2$ (`(1 - s) != 1 / (1 + s)`) — at institutional notionals (`$10M+`), that $s^2$ discrepancy causes 1+ minor unit mismatches!

## 4. Final Leg Deliverable

- `net_source_major = to_major(net_source_minor, source_ccy)`
- `dest_major = net_source_major * effective_rate`
- `dest_minor = to_minor_half_even(dest_major, dest_ccy)`
- Edge liquidity check: `gross_source_minor <= edge.max_notional_minor` (if `edge.max_notional_minor is not None`).

## 5. Worked Fee + Tier + Inversion + Half-Even Examples

1. **Exact Tier Boundary (`$100,000.00 USD -> EUR`)**:
   - `gross_source_minor = 10_000_000` (`100_000.00 USD`), `notional_usd = 100000`.
   - Tier `institutional` has `min_usd = 100000`, `max_usd = 1000000` (`100000 >= 100000` and `< 1000000`) -> `spread_bps = 2.0`.
   - `USD->EUR` corridor rule: `fixed_fee_minor = 500`, `fee_bps = 1.5`, `min = 500`, `max = 15000`.
   - `pct_fee = 10_000_000 * 1.5 / 10_000 = 1500`. `raw_fee = 500 + 1500 = 2000`. Clamped to `[500, 15000]` -> `fee_minor = 2000` (`$20.00`).
   - `net_source_minor = 9_998_000` (`99_980.00 USD`).
2. **Fee Cap Enforcement (`$2,000,000.00 USD -> EUR`)**:
   - `gross_source_minor = 200_000_000`.
   - `pct_fee = 200_000_000 * 1.5 / 10_000 = 30000`. `raw_fee = 30500`.
   - Clamped to `max_fee_minor = 15000` (`$150.00`) -> `net_source_minor = 199_985_000`.
   - `notional_usd = 2_000_000 >= 1_000_000` -> `prime` tier (`spread_bps = 0.5`).
3. **Inverted Quote (`JPY -> USD`, `mid_rate = 149.85`, `is_inverted = True`)**:
   - `effective_rate = Decimal("1") / (Decimal("149.85") * (Decimal("1") + spread_bps / Decimal("10000")))`.
   - Note that `effective_rate` is NOT truncated before multiplying by `net_source_major`; only the final `dest_major` is quantized to `dest_ccy` minor units via `ROUND_HALF_EVEN`.
