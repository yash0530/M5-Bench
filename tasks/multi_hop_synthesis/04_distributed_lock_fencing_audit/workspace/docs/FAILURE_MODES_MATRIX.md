# Cross-Module Failure Modes & Cooldown Recovery Reference

This document maps multi-hop failure interactions across `clock.py`, `lease_manager.py`, `storage.py`, and `recovery.py`.

## 1. Worked Multi-Hop Split-Brain Scenarios

### Scenario A: Skewed Holder + Cooldown Boundary + Zombie Cross-Key Write
1. Coordinator grants `token=1` on `"shard-1"` (`issued=10_000`, `ttl=5_000`, `expires=15_000`).
2. Holder A writes `("shard-1", "key_a", "v1")` at `client_now_ms=14_499` (`14_499 + 500 < 15_000` -> allowed).
3. At `client_now_ms=14_500`: `14_500 + 500 == 15_000` is NOT `< 15_000` -> `can_holder_write` returns `False`, and `execute_guarded_write` raises `ClientLeaseUnsafeError`!
4. At `coord_now_ms=15_999`: `15_999 < 15_000 + 1_000` -> `acquire("shard-1", "w2", ...)` returns `None` (cooldown still active).
5. At `coord_now_ms=16_000`: `16_000 >= 15_000 + 1_000` -> `acquire()` expires `token=1` and grants `token=2` to `w2`.
6. `w2` writes `("shard-1", "key_b", "v2")` with `token=2` (`hwm["shard-1"]` becomes `2`).
7. Delayed packet from `w1` (`token=1`) tries `fenced_write("shard-1", "key_c", "zombie", token=1)`:
   - Even though `"key_c"` has never been written before, `hwm["shard-1"] == 2 > 1`, so `storage.py` raises `StaleTokenError`!

### Scenario B: Renewal Token Stability + Stale Release Isolation
1. `w1` holds `token=1` on `"shard-1"` (`expires=15_000`).
2. At `coord_now_ms=14_000`, `w1` calls `renew("shard-1", "w1", fencing_token=1, ttl_ms=5000, coord_now_ms=14_000)`:
   - Returns `Lease(fencing_token=1, expires_at_ms=19_000)` — **token remains `1`!**
3. Later `w1` releases `token=1` cleanly (`release("shard-1", "w1", 1, 14_500)`).
4. `w2` immediately acquires `"shard-1"` at `14_501` (clean release needs no cooldown) and gets **`token=2`** (monotonicity preserved!).
5. A stale process of `w1` holding `token=1` calls `release("shard-1", "w1", fencing_token=1, 14_600)` or `fenced_cas("shard-1", "key_a", expected_version=99, new_value="x", fencing_token=1)`:
   - `release` raises `StaleTokenError` (leaving `w2`'s lease intact).
   - `fenced_cas` checks `token < hwm` BEFORE `expected_version`, raising `StaleTokenError` (not `CasConflictError`!).

### Scenario C: Crash Recovery with `STORAGE_BARRIER`, `STORAGE_INTENT`, and Post-Release Crash
1. WAL contains:
   - `GRANT(token=1)` on `"shard-1"`
   - `STORAGE_COMMIT(token=1, PUT("k1", "a"))`
   - `RELEASE(token=1)`
   - `GRANT(token=2)` on `"shard-1"`
   - `STORAGE_BARRIER(token=2)`
   - `STORAGE_INTENT(token=2, PUT("k_uncommitted", "bad"))` (crash before commit!)
   - `RELEASE(token=2)`
2. Coordinator and storage crash and restart via `recover_cluster(wal, bounds, recovery_now_ms=20_000)`:
   - `"k_uncommitted"` MUST NOT exist in recovered storage (`STORAGE_INTENT` discarded).
   - `recovered.storage.high_watermark("shard-1")` MUST be `2` (`STORAGE_BARRIER` honored).
   - `recovered.coordinator.acquire("shard-1", "w3", 5000, 20_000)` MUST grant **`token=3`** (NOT `token=1`!) at `epoch=2`.
3. `audit_wal_history(wal, bounds)` MUST report `ok=True`.

### Scenario D: Atomic Multi-Key Batch Rollback
1. `"shard-1"` has `"k1" -> version 1`, `"k2" -> version 1`.
2. `fenced_batch_write("shard-1", (PUT("k1", "new"), CAS("k2", expected_version=99, value="bad")), token=2)`:
   - Raises `CasConflictError`.
   - `"k1"` MUST remain at its prior value and `version=1` (`hwm` unchanged, no `STORAGE_COMMIT` appended).

### Scenario E: Cross-Node Consistency & Follower Replication Parity Check
1. `w1` acquires `"shard-1"` (`token=1`), writes `k1="v1"`, renews (`token` stays `1`), and releases cleanly.
2. `w2` acquires `"shard-1"` (`token=2`), calls `advance_barrier("shard-1", 2)`, executes an atomic `fenced_batch_write` putting `k2="v2"` and deleting `k1`.
3. Both `verify_cluster_consistency(mgr, storage, bounds)` and `verify_primary_follower_parity(storage, mgr.wal, mgr.epoch)` MUST report `ok=True` / `parity_ok=True`:
   - `storage.high_watermark("shard-1") == 2`
   - `storage.read("shard-1", "k1") is None`
   - `storage.read("shard-1", "k2") == StoredValue(value="v2", version=1, last_token=2)`
   - Attempting `fenced_write("shard-1", "k1", "zombie", fencing_token=1)` MUST raise `StaleTokenError` even though `k1` was deleted!
