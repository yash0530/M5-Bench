# BastionLease Operations & Split-Brain Audit Runbook

This runbook explains how to replay production incidents using `audit.py` and `telemetry.py` and verify all 4 fencing invariants end-to-end.

## 1. Worked Multi-Hop Split-Brain & Crash-Recovery Trace

Consider a cluster with `max_clock_skew_ms = 500`, `reacquire_cooldown_ms = 1000`, `min_ttl_ms = 1000`:

1. **T = 10,000 ms**: `worker-A` acquires `"shard-01"` (`ttl = 5000`) -> `Lease(token=1, expires_at_ms=15_000, epoch=1)`.
   - `worker-A` writes `("shard-01", "leader", "A")` with `token=1` -> succeeds (`hwm["shard-01"] = 1`).
2. **T = 14,500 ms**: `worker-A`'s local clock is skewed `-500 ms` behind, or ahead `+500 ms`:
   - If `worker-A`'s local clock is `14,500`, `client_now_ms + 500 == 15_000` is NOT `< 15_000`, so `can_holder_write` returns `False`! `worker-A` refuses to send an unsafe write.
3. **T = 15,500 ms**: Coordinator receives `acquire("shard-01", "worker-B", 5000, 15_500)`:
   - Because `15_500 < 15_000 + 1_000 (16_000)`, cooldown has NOT elapsed -> `acquire()` returns `None`!
4. **T = 16,000 ms**: Exact cooldown boundary (`16_000 >= 15_000 + 1_000`):
   - `acquire("shard-01", "worker-B", 5000, 16_000)` expires `worker-A` (`EXPIRE`), grants `worker-B` `token=2` (`expires_at_ms=21_000`).
5. **T = 16,100 ms**: `worker-B` calls `storage.advance_barrier("shard-01", token=2)` (`hwm=2`), OR writes `("shard-01", "epoch_marker", "2")` with `token=2`.
   - Delayed zombie write from `worker-A` (`token=1`) targeting a *different* key `("shard-01", "payload", "stale")` is rejected with `StaleTokenError` because `1 < hwm["shard-01"] (2)`!
6. **T = 16,200 ms**: `worker-B` calls `release("shard-01", "worker-B", token=2, 16_200)`, then the coordinator **crashes** and restarts at `T = 16_300 ms`:
   - `recover_coordinator(wal, bounds, 16_300)` replays `GRANT(1)`, `EXPIRE(1)`, `GRANT(2)`, `RELEASE(2)` -> `active_leases` is empty, `epoch` increments to `2`, and `_max_issued_token["shard-01"]` MUST still be `2`!
   - When `worker-C` acquires `"shard-01"` after recovery, it receives `token=3` (NOT `token=1`!).

## 2. Diagnostic Failure Signatures

| Symptom | Root Cause Module | Spec Reference |
|---|---|---|
| Holder writes at `client_now == expires_at - skew` | `clock.py` | `CLOCK_SKEW_AND_GRACE_SPEC.md` §2.1 |
| New owner steals lease before `expires_at + cooldown` | `clock.py` / `lease_manager.py` | `CLOCK_SKEW_AND_GRACE_SPEC.md` §2.3 |
| Renewal bumps `fencing_token` or skips token check | `lease_manager.py` | `LEASE_PROTOCOL_SPEC.md` §1.2 |
| Fencing token resets to `1` after `release()` or crash | `lease_manager.py` / `recovery.py` | `LEASE_PROTOCOL_SPEC.md` §1.1 & ADR-022 |
| Zombie `token=1` writes to new key after `token=2` wrote another key | `storage.py` | `STORAGE_FENCING_SPEC.md` §1 |
| Stale CAS returns `CasConflictError` instead of `StaleTokenError` | `storage.py` | `STORAGE_FENCING_SPEC.md` §2.1 |
| Failed batch write partially mutates storage keys | `storage.py` | `STORAGE_FENCING_SPEC.md` §2.2 |
| Uncommitted `STORAGE_INTENT` applied or `hwm` lost on restart | `recovery.py` | `CRASH_RECOVERY_ADR.md` §2 |
