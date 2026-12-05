# Multi-Hop FX Routing Protocol Specification

**Status:** Normative  
**Applies to:** `src/meridian_fx/router.py`, `docs/SETTLEMENT_ADR.md`

## 1. Why Log-Rate Dijkstra Is Invalid

Standard shortest-path algorithms assume edge weights combine additively (`log(r1) + log(r2)`) and obey optimal substructure. In institutional FX settlement:
1. Each corridor charges a **clamped fixed + bps source fee** (`FeeRule`), making the multiplicative ratio non-linear with notional.
2. Each hop applies **per-hop integer `ROUND_HALF_EVEN`**, so `round(round(x * r1) * r2)` does not factor cleanly into `log(r1) + log(r2)`.
3. A path with a slightly higher nominal rate might cross a **clearing cutoff** or **Friday/Sunday Gulf weekend mismatch**, rolling settlement past `max_settlement_days`.

Therefore, `router.py` MUST perform bounded simple-path search simulating exact integer `price_hop()` and `resolve_hop_dates()` at every step!

## 2. Constraints on Candidate Routes

Given `RouteRequest(source_ccy, dest_ccy, gross_source_minor, exec_ts_utc, max_hops, max_settlement_days)`:
1. **Simple Paths Only**: A route MUST NOT visit any currency more than once (`next_ccy not in visited_ccys`), preventing triangular cycles.
2. **Hop Bound**: `1 <= len(legs) <= request.max_hops`.
3. **Quote Validity & Liquidity**:
   - `edge.valid_until_utc is None` or `request.exec_ts_utc <= edge.valid_until_utc` (inclusive!).
   - `edge.max_notional_minor is None` or `current_minor <= edge.max_notional_minor`.
   - `net_source_minor > 0` and `dest_minor > 0`.
4. **Calendar & SLA**:
   - Each hop resolves causally via `calendar.resolve_hop_dates`.
   - `(final_settlement_date - req_date).days <= request.max_settlement_days` (when `max_settlement_days` is not `None`).
5. **No Viable Route**:
   - If `source_ccy == dest_ccy`: raise `InvalidRouteRequestError` (self-conversion is invalid).
   - If no candidate route satisfies all constraints: raise `NoRouteFoundError`.

## 3. Optimal Route Selection

Among all valid candidate routes, select the single winner maximizing `dest_minor` and breaking ties strictly according to `docs/SETTLEMENT_ADR.md`.

## 4. Multi-Edge Corridor Handling & Pruning Safety

- Multiple `QuoteEdge` records may exist for the same `(source_ccy, dest_ccy)` pair (for instance, a tighter-spread low-liquidity CLS quote `max_notional_minor = 5_000_000_00` alongside a wider-spread deep block quote `max_notional_minor = 20_000_000_00`, or a `T+0` quote vs a `T+1` quote).
- Search MUST explore every valid edge from `cur_ccy` whose `valid_until_utc`, `max_notional_minor`, and `visited` checks pass — do NOT collapse `(source_ccy, dest_ccy)` to a single quote prior to checking notionals and settlement SLAs!
- Pruning by `visited` currency (`next_ccy not in visited`) prevents cycles (`USD -> EUR -> USD -> JPY`), while allowing distinct intermediate currencies (`USD -> EUR -> JPY` vs `USD -> GBP -> JPY`).
- Note on quote expiry boundary: `request.exec_ts_utc <= edge.valid_until_utc` is **inclusive** (`exec_ts_utc == valid_until_utc` is still valid; `exec_ts_utc > valid_until_utc` is expired).

## 5. Worked Multi-Hop Liquidity Fallback & SLA Filtering Scenario

Suppose a treasury desk requests `USD -> JPY` for `300_000_00` (`$300,000.00`) at `2026-06-15T05:00:00Z` (`max_hops=3`, `max_settlement_days=1`) given:
1. Direct tight quote `q-usd-jpy-tight` (`mid_rate=150.20`, `max_notional_minor=200_000_00`, `lag=0`):
   - **Rejected**: `300_000_00 > 200_000_00` (`max_notional_minor` exceeded!).
2. 2-hop via `GBP` (`USD -> GBP` `lag=0` -> `GBP -> JPY` `lag=2` or `lag=1` across UK Bank Holiday):
   - If `total_settlement_days > 1`, **rejected** by `max_settlement_days = 1`.
3. 2-hop via `EUR` (`USD -> EUR` `max_notional_minor=500_000_00`, `lag=0` -> `EUR -> JPY` `max_notional_minor=300_000_00`, `lag=0`):
   - Note that Hop 2 checks `eur_minor <= 300_000_00` (the intermediate `EUR` minor amount output from Hop 1, which is `~276_400_00` EUR cents <= `300_000_00`!).
   - Both `FEDWIRE`, `TARGET2`, and `BOJ_NET` settle on `2026-06-15` because `05:00Z <= 06:00Z` -> `total_settlement_days = 0 <= 1`.
   - **Selected** as the winning route!

## 6. Determinism & `plan_audit.py` Compatibility

Every `RoutePlan` returned by `find_best_route` or `find_all_valid_routes` MUST pass `plan_audit.audit_route_plan(request, plan, market).ok == True`. Any violation (non-causal dates, weekend/holiday execution, exceeded notional cap, cycle, or SLA breach) indicates a bug in `calendar.py`, `pricing.py`, or `router.py`.
