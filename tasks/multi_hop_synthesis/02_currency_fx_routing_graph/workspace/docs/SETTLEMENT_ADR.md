# ADR-009: Deterministic Route Tie-Breaking & Settlement Voucher Integrity

- **Date:** 2026-07-04
- **Status:** Accepted
- **Owners:** Treasury Core & Clearing Operations

## Decision

1. **Deterministic Tie-Breaking Order**:
   When comparing candidate `RoutePlan`s `A` and `B`, `A` is strictly preferred over `B` iff the key tuple of `A` is smaller under:
   ```python
   key(plan) = (
       -plan.dest_minor,            # 1. Maximize delivered destination minor units
       plan.total_settlement_days,  # 2. Minimize calendar settlement days
       len(plan.legs),              # 3. Minimize number of FX hops
       plan.currency_path,          # 4. Lexicographically smallest currency tuple, e.g. ("USD", "EUR", "JPY")
   )
   ```
   (Equivalently, `max()` over `(-plan.total_settlement_days, -len(plan.legs), ...)` is error-prone for string tuples; using `min()` over the tuple above is exact and unambiguous!)

2. **Settlement Voucher Auditability**:
   - Every `RoutePlan` returned by `find_best_route()` must allow `ledger_audit.issue_voucher(request, plan)` to produce a `SettlementVoucher` whose `voucher_digest` hashes all `HopExecution` fields (`source_ccy`, `dest_ccy`, `gross_source_minor`, `fee_minor`, `net_source_minor`, `dest_minor`, `applied_spread_bps`, `effective_rate`, `exec_date`, `settlement_date`), `total_settlement_days`, and `currency_path`.
   - Because `pricing.py` and `calendar.py` run deterministically, replaying `issue_voucher` on the winning route yields an identical SHA-256 digest across runs.

## 3. Worked Tie-Breaking Matrix

| Candidate | `dest_minor` | `total_settlement_days` | `len(legs)` | `currency_path` | Winner? | Reason |
|---|---:|---:|---:|---|---|---|
| A | `15_000_000` | `1` | `2` | `("USD", "EUR", "JPY")` | No | Lower `dest_minor` than B/C/D |
| B | `15_000_100` | `2` | `1` | `("USD", "JPY")` | No | Same `dest_minor` as C/D, slower `total_settlement_days` (`2 > 1`) |
| C | `15_000_100` | `1` | `2` | `("USD", "GBP", "JPY")` | No | Same `dest_minor` & days & hops as D, `"GBP" > "EUR"` lexicographically |
| D | `15_000_100` | `1` | `2` | `("USD", "EUR", "JPY")` | **Yes** | Wins on lexicographical path after tying on `dest_minor`, days, and hops |
| E | `15_000_100` | `1` | `1` | `("USD", "JPY")` | Would beat D | Fewer hops (`1 < 2`) wins before path comparison |

## 4. Quote Edge Expiry & Liquidity Rules

- `QuoteEdge.valid_until_utc`: checked against `request.exec_ts_utc` (`request.exec_ts_utc <= valid_until_utc`). Boundary equality is valid.
- `QuoteEdge.max_notional_minor`: checked against `cur_minor` (the gross input minor units entering that specific hop). If `cur_minor > max_notional_minor`, that edge is skipped without raising, allowing fallback to deeper or multi-hop quotes.
