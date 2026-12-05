# Rounding and Currency Decimal Specification

**Status:** Normative  
**Applies to:** `src/meridian_fx/rounding.py`, `specs/currencies.json`

## 1. Integer Minor Units & Currency Exponents

All monetary quantities in `RouteRequest`, `QuoteEdge.max_notional_minor`, `HopExecution`, and `RoutePlan` are represented in **integer minor units** of their respective currency:

- `USD` (`minor_digits = 2`): `100` minor units = `1.00 USD`
- `EUR` (`minor_digits = 2`): `100` minor units = `1.00 EUR`
- `JPY` (`minor_digits = 0`): `100` minor units = `100 JPY`
- `BHD` (`minor_digits = 3`): `1000` minor units = `1.000 BHD`
- `KWD` (`minor_digits = 3`): `1000` minor units = `1.000 KWD`
- `CLP` (`minor_digits = 0`): `100` minor units = `100 CLP`

Unknown currency codes (not present in `currencies` registry) MUST raise `UnknownCurrencyError` — never silently assume `minor_digits = 2`!

## 2. Exact `Decimal` Conversion Rules

1. `to_major(minor: int, ccy: str, currencies: dict[str, CurrencySpec]) -> Decimal`:
   - `Decimal(minor) / (Decimal(10) ** spec.minor_digits)`
2. `to_minor_half_even(major: Decimal | str, ccy: str, currencies: dict[str, CurrencySpec]) -> int`:
   - Scale `Decimal(major) * (Decimal(10) ** spec.minor_digits)` and quantize to `Decimal("1")` using `decimal.ROUND_HALF_EVEN`.
   - Return `int(...)`.
3. `round_minor_decimal(minor_amount: Decimal, rounding=ROUND_HALF_EVEN) -> int`:
   - Quantize fractional minor units directly to `Decimal("1")` using `ROUND_HALF_EVEN`.

## 3. Per-Hop Banker's Rounding Invariant

In a multi-hop route `A -> B -> C`:
- Hop 1 computes `net_A_minor` (after source fee), converts to `B`, and immediately rounds to integer `B` minor units (`b_minor: int`) via `ROUND_HALF_EVEN`.
- Hop 2 receives `b_minor: int` (NOT an unrounded intermediate `Decimal` or `float` from Hop 1!) as its `gross_source_minor`.
- Rationale: real treasury clearing rails settle discrete integer minor units at each intermediate Nostro account; carrying unrounded sub-cent/sub-yen precision across hops misstates actual ledger postings.

## 4. Forbidden Operations

- IEEE-754 `float` MUST NOT appear anywhere in monetary amount, fee, spread, or rate arithmetic (`Decimal(str(rate))` if parsing strings; `QuoteEdge.mid_rate` is already `Decimal`).
- `ROUND_HALF_UP` is forbidden for FX settlement conversion and fee calculations.

## 5. Precision & Quantization Guarantees

1. Intermediate `Decimal` arithmetic (`notional_usd`, `effective_rate`, `dest_major`) MUST preserve full `Decimal` precision (default 28 significant digits) until the final `to_minor_half_even` step of each hop.
2. Example showing `float` drift vs `Decimal`:
   - For `10_000_000` minor `USD` (`$100,000.00`) converted at `mid_rate = 0.92165899` with `spread_bps = 2.0`:
     `Decimal("0.92165899") * Decimal("0.9998") = Decimal("0.921474658202")`.
   - `to_minor_half_even` multiplies by `100` and quantizes to `1` via `ROUND_HALF_EVEN`.
3. `to_major` and `to_minor_half_even` MUST both validate `ccy in currencies` via `get_currency_spec(ccy, currencies)` and raise `UnknownCurrencyError` on unknown ISO codes rather than falling back to `minor_digits = 2`.
