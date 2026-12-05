# MeridianFX Architecture

MeridianFX separates FX pricing, calendar settlement rolling, and graph path optimization into strictly typed stages so treasury audits can replay every basis point and value date deterministically.

## Resolution Flow

```text
RouteRequest(source_ccy, dest_ccy, gross_source_minor, exec_ts_utc, max_hops, max_settlement_days)
   │
   ├─► 1. rounding.py   Convert minor integers <-> Decimal scaled by CurrencySpec.minor_digits
   │                    Enforce per-hop ROUND_HALF_EVEN back to integer minor units
   │
   ├─► 2. pricing.py    Compute USD-equivalent notional -> select inclusive spread tier
   │                    Deduct clamped source-currency fee -> apply directional spread -> round
   │
   ├─► 3. calendar.py   Check both source and destination clearing rails + cutoffs
   │                    Roll settlement date forward causally across sequential hops
   │
   ├─► 4. router.py     Bounded simple-path search over QuoteEdges (exact per-hop simulation,
   │                    liquidity cap enforcement, SLA check, deterministic tie-breaking)
   │
   └─► 5. ledger_audit.py  Emit SettlementVoucher with canonical SHA-256 route digest
```

## Module Contracts

- **`models.py` (protected)**: Defines `CurrencySpec`, `QuoteEdge`, `FeeRule`, `SpreadTier`, `HopExecution`, `RoutePlan`, `RouteRequest`, and `SettlementVoucher`.
- **`ledger_audit.py` (protected)**: Computes deterministic `voucher_digest` over all leg amounts, fees, applied spreads, settlement dates, and tie-break metadata.
- **`rounding.py`**: Must use `decimal.Decimal` exclusively (no IEEE-754 `float`). Every hop produces an integer `dest_minor` before the next hop begins.
- **`pricing.py`**: Evaluates a single `QuoteEdge` using `rounding.py` and `specs/fee_schedules.json` rules.
- **`calendar.py`**: Determines exact `(execution_date, settlement_date)` for a hop given current date/timestamp, clearing rail rules, and causal lower bound from the previous hop.
- **`router.py`**: Orchestrates bounded simple-path search without invalid Dijkstra/log-rate shortcuts that break under fixed fees and integer per-hop rounding.
- **`liquidity.py` / `analytics.py` / `plan_audit.py` / `compliance.py` / `replay.py` (protected)**: Downstream Nostro accounting, slippage attribution, invariant verification, ticket-limit compliance, and deterministic SHA-256 voucher replay modules.

## Cross-Module Dependencies

```text
currencies.json ──► rounding.py ──► pricing.py ──► router.py ──► ledger_audit.py
fee_schedules.json ─────────────────┘               ▲    │
holiday_calendars.json ────────► calendar.py ───────┘    └──► plan_audit.py / liquidity.py
treasury_corridor_matrix.json ──────────────────────────────► compliance.py
```

### Key Architectural Invariants

1. **No Hidden State**: `MarketSnapshot` is immutable; neither `pricing.py`, `calendar.py`, nor `router.py` may mutate quotes, fee rules, or holiday calendars.
2. **Strict Separation of Minor vs Major Units**: Only `rounding.py` converts between integer minor units and major `Decimal` values. All cross-module interfaces pass integer minor units (`gross_source_minor`, `fee_minor`, `net_source_minor`, `dest_minor`).
3. **Fail-Fast Validation**: Unknown currencies raise `UnknownCurrencyError`; invalid route parameters (`source == dest`, `gross <= 0`, `max_hops < 1`) raise `InvalidRouteRequestError`; unreachable/SLA-violating queries raise `NoRouteFoundError`.
4. **Canonical Audit Replay**: Given identical `(RouteRequest, MarketSnapshot)`, `replay_and_verify_voucher()` must reproduce the exact `voucher_digest` across repeated invocations.
