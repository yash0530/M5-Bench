# Split-Brain Audit Guide & Retry State Machine

This guide documents the end-to-end client/coordinator/storage retry protocol and explains how `audit.py` and `cluster_verifier.py` classify split-brain anomalies.

## 1. Client Lock-Holder State Machine

```text
  [UNHELD] ──acquire()──► [HELD(token=T, exp=E)]
                             │
                             ├─ client_now + skew < E : safe to issue write/cas/batch
                             │
                             ├─ client_now + skew >= E : client MUST halt writes & call renew()
                             │     ├─ renew() succeeds ──► [HELD(token=T, exp=E_new)] (same token!)
                             │     └─ renew() fails    ──► [UNHELD] (must re-acquire new token)
                             │
                             └─ release(token=T) ──────► [UNHELD]
```

### 1.1 Why Token Preservation Across Renewal Matters

- A client holding `token=T` may have pipelined `fenced_batch_write(..., token=T)` while concurrently calling `renew(..., expected_token=T)`.
- If `renew()` erroneously bumped `fencing_token` to `T + 1` AND updated `storage`, or if `renew()` succeeded without checking `expected_token == cur.fencing_token`, either in-flight writes with `T` would fail spuriously OR an evicted zombie could extend its own expired lease!
- Per `LEASE_PROTOCOL_SPEC.md` §1.2, `renew()` MUST verify `cur.fencing_token == fencing_token` and return a `Lease` with **the exact same `fencing_token`**.

## 2. Exception Precedence Tables

### 2.1 `LeaseManager.renew()` & `release()` Check Order

| Check | Failure Exception | Rationale |
|---|---|---|
| `ttl_ms` out of `[min_ttl_ms, max_ttl_ms]` (`renew` only) | `InvalidLeaseRequestError` | Reject malformed request parameters immediately |
| `lock_key` has no active lease | `LeaseNotFoundError` | Cannot renew or release an unheld lock |
| `cur.fencing_token != fencing_token` | `StaleTokenError` | Stale zombie token MUST be reported as `StaleTokenError` before owner/expiry checks |
| `cur.owner_id != owner_id` | `LeaseOwnershipError` | Non-owner cannot mutate another owner's active lease |
| `coord_now_ms >= cur.expires_at_ms` (`renew` only) | `LeaseExpiredError` | Expired lease cannot be renewed; must wait for cooldown & re-acquire |

### 2.2 `FencedStorageEngine` Check Order

| Check | Failure Exception | Side Effect on `self._data` / `self._high_watermark` |
|---|---|---|
| `fencing_token <= 0` or `fencing_token < hwm[lock_key]` | `StaleTokenError` | **None** |
| Empty batch (`ops == ()`) or unknown `op_type` | `InvalidStorageOpError` | **None** |
| `CAS` `cur_version != expected_version` (in `fenced_cas` or `fenced_batch_write`) | `CasConflictError` | **None** (atomic rollback!) |

## 3. Multi-Shard Interleaved Crash Recovery Scenarios

Suppose a WAL contains interleaved records for `"shard-A"` and `"shard-B"`, plus an uncommitted `STORAGE_INTENT` on `"shard-A"` right before crash:
- `"shard-A"`: `GRANT(t=1)`, `STORAGE_COMMIT(t=1, PUT k1=10)`, `RELEASE(t=1)`, `GRANT(t=2)`, `STORAGE_BARRIER(t=2)`, `STORAGE_INTENT(t=2, PUT k2=99)` (crashed before commit!)
- `"shard-B"`: `GRANT(t=1)`, `STORAGE_COMMIT(t=1, PUT x=1)`, `STORAGE_COMMIT(t=1, DELETE x)`

After `recover_cluster(wal, bounds, recovery_now_ms)`:
1. `"shard-A"` storage MUST contain `k1=10` and MUST **NOT** contain `k2=99` (`STORAGE_INTENT` discarded!).
2. `"shard-A"` `high_watermark` MUST be `2` (`STORAGE_BARRIER(t=2)` preserved!).
3. `"shard-B"` storage is empty (due to `DELETE x`), yet `"shard-B"` `high_watermark` MUST still be `1` (survives key deletion!).
4. Coordinator `max_issued_token` MUST be `{"shard-A": 2, "shard-B": 1}` even if `"shard-A"` had also been `RELEASE`d prior to the crash.
