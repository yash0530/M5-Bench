# Clock-Skew & Cooldown Grace Bounds Specification

**Status:** Normative  
**Applies to:** `src/bastion_lease/clock.py`, `specs/cluster_bounds.json`

## 1. Bounded Clock-Drift Model

Cluster nodes obey `ClusterBounds` loaded from `specs/cluster_bounds.json`:
- `max_clock_skew_ms: int` (default `500`): maximum wall-clock offset between any client holder and the coordinator (`|client_clock - coordinator_clock| <= max_clock_skew_ms`).
- `reacquire_cooldown_ms: int` (default `1000`): mandatory safety cooldown after `expires_at_ms` before the coordinator may grant the same `lock_key` to a new owner (`reacquire_cooldown_ms >= 2 * max_clock_skew_ms`).
- `min_ttl_ms: int` (default `1000`), `max_ttl_ms: int` (default `60000`).

## 2. Asymmetric Safety Predicates

### 2.1 Holder-Side Write Safety (`can_holder_write`)

A client holding `lease` whose local clock reads `client_now_ms` MUST account for the worst case where the coordinator is up to `max_clock_skew_ms` ahead:
- Return `True` iff:
  `client_now_ms + bounds.max_clock_skew_ms < lease.expires_at_ms` (strict `<`!).
- Boundary case: if `client_now_ms + max_clock_skew_ms == lease.expires_at_ms`, the coordinator clock may already be at `expires_at_ms`, so `can_holder_write` MUST return `False`!

### 2.2 Coordinator-Side Renewal Eligibility (`can_renew_lease`)

On the coordinator (authoritative coordinator clock `coord_now_ms`):
- A lease is eligible for renewal iff:
  `coord_now_ms < lease.expires_at_ms` (strict `<`!).
- If `coord_now_ms >= lease.expires_at_ms`, the lease has already expired on the coordinator and MUST NOT be renewed (must raise `LeaseExpiredError` and wait for cooldown or re-acquire with a new fencing token).

### 2.3 Coordinator-Side Reclaim Eligibility (`is_lease_reclaimable`)

When `lock_key` has an un-released `lease`:
- Even after `lease.expires_at_ms`, the previous holder might still think the lease is valid (or have an in-flight RPC delayed by skew).
- The coordinator MUST NOT reclaim/re-grant `lock_key` to a new owner until:
  `coord_now_ms >= lease.expires_at_ms + bounds.reacquire_cooldown_ms` (**inclusive `>=`**!).
- Boundary case:
  - At `coord_now_ms = lease.expires_at_ms + bounds.reacquire_cooldown_ms - 1`: `False` (still in cooldown grace window).
  - At `coord_now_ms = lease.expires_at_ms + bounds.reacquire_cooldown_ms`: `True` (reclaimable!).

## 3. Why Symmetric Checks Fail

If both holder and coordinator use `now_ms < expires_at_ms` without skew/cooldown padding:
- Suppose `expires_at_ms = 10_000`, `max_clock_skew_ms = 500`.
- At true time `10_100`: Coordinator (`10_100 >= 10_000`) expires Owner A and grants Owner B (`token=2`). Meanwhile Owner A's slow clock reads `9_600 < 10_000`, so Owner A believes it still holds `token=1` and emits concurrent writes!
- With asymmetric padding (`client_now + 500 < 10_000` -> Owner A stops by true time `9_500 + 500 = 10_000`, and Coordinator waits until `10_000 + 1_000 = 11_000`), there is a guaranteed `1_000 ms` silence gap before Owner B begins.

## 4. Exact Boundary Reference Table (`expires_at_ms = 15_000`, `skew = 500`, `cooldown = 1_000`)

| Function | Timestamp Checked | Expected Result | Rationale |
|---|---|---|---|
| `can_holder_write` | `client_now_ms = 14_499` | `True` | `14_499 + 500 = 14_999 < 15_000` |
| `can_holder_write` | `client_now_ms = 14_500` | `False` | `14_500 + 500 = 15_000` not `< 15_000` |
| `can_renew_lease` | `coord_now_ms = 14_999` | `True` | `14_999 < 15_000` |
| `can_renew_lease` | `coord_now_ms = 15_000` | `False` | `15_000` not `< 15_000` |
| `is_lease_reclaimable` | `coord_now_ms = 15_999` | `False` | `15_999 < 15_000 + 1_000` |
| `is_lease_reclaimable` | `coord_now_ms = 16_000` | `True` | `16_000 >= 15_000 + 1_000` (inclusive!) |
