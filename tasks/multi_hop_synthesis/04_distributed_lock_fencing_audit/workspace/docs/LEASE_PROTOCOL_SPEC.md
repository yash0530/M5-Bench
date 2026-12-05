# Distributed Lease Protocol & Monotonic Fencing Token Specification

**Status:** Normative  
**Applies to:** `src/bastion_lease/lease_manager.py`, `src/bastion_lease/wal.py`

## 1. Lease Lifecycle Operations

Every mutation on `LeaseManager` appends a durable `WALRecord` to `self.wal` **before** returning to the caller.

### 1.1 `acquire(lock_key, owner_id, ttl_ms, coord_now_ms) -> Lease | None`

1. Validate `bounds.min_ttl_ms <= ttl_ms <= bounds.max_ttl_ms` (else raise `InvalidLeaseRequestError`).
2. Check current active lease `cur = self._active_leases.get(lock_key)`:
   - If `cur is not None`:
     - If `not is_lease_reclaimable(cur, coord_now_ms, self.bounds)`: return `None` (lock busy or in cooldown grace window — **never** steal an active or cooling-down lease, even for the same `owner_id`!).
     - Otherwise (reclaimable!): append `WALRecordType.EXPIRE` for `(lock_key, cur.owner_id, cur.fencing_token, cur.expires_at_ms, self.epoch)` and clear `cur`.
3. Allocate strictly monotonic token:
   - `token = self._max_issued_token.get(lock_key, 0) + 1`
   - `self._max_issued_token[lock_key] = token`
   - Crucially: `token` MUST NEVER decrease or reset to `1` after `release()`, `EXPIRE`, or coordinator crash recovery!
4. Create `Lease(lock_key, owner_id, fencing_token=token, issued_at_ms=coord_now_ms, expires_at_ms=coord_now_ms + ttl_ms, coordinator_epoch=self.epoch)`.
5. Append `WALRecordType.GRANT` to `self.wal`, store in `self._active_leases[lock_key]`, and return `lease`.

### 1.2 `renew(lock_key, owner_id, fencing_token, ttl_ms, coord_now_ms) -> Lease`

1. Validate `ttl_ms` within `[min_ttl_ms, max_ttl_ms]`.
2. Require `cur = self._active_leases.get(lock_key)` is not `None` (else raise `LeaseNotFoundError`).
3. Verify `cur.fencing_token == fencing_token` (else raise `StaleTokenError` — checked **before** `owner_id` or expiry so stale zombie renewals are always classified as `StaleTokenError`!).
4. Verify `cur.owner_id == owner_id` (else raise `LeaseOwnershipError`).
5. Verify `can_renew_lease(cur, coord_now_ms)` (`coord_now_ms < cur.expires_at_ms`, else raise `LeaseExpiredError`).
6. **Token Preservation Invariant**:
   - Renewal extends `expires_at_ms = coord_now_ms + ttl_ms` while keeping **`fencing_token` UNCHANGED** (`cur.fencing_token`)!
   - Incrementing `fencing_token` on renewal is **forbidden** because legitimate holders pipeline storage writes with their acquired token across renewals.
7. Append `WALRecordType.RENEW` to `self.wal`, update `self._active_leases[lock_key]`, and return the renewed `Lease`.

### 1.3 `release(lock_key, owner_id, fencing_token, coord_now_ms) -> None`

1. Require `cur = self._active_leases.get(lock_key)` is not `None` (else raise `LeaseNotFoundError`).
2. Verify `cur.fencing_token == fencing_token` (else raise `StaleTokenError`!).
3. Verify `cur.owner_id == owner_id` (else raise `LeaseOwnershipError`).
4. Remove `lock_key` from `self._active_leases` (preserving `_max_issued_token[lock_key]`!) and append `WALRecordType.RELEASE` to `self.wal`.
   - After clean explicit `release()`, `lock_key` is immediately available for `acquire()` without waiting for `reacquire_cooldown_ms`, and the next `acquire()` receives `fencing_token = _max_issued_token[lock_key] + 1`.

## 2. Boundary & Multi-Owner Re-Acquisition Rules

1. **Same-Owner Re-Acquisition**:
   - If `owner_A` currently holds an active (non-reclaimable) lease on `lock_key` and calls `acquire(lock_key, "owner_A", ...)`, `acquire()` MUST return `None` (no silent re-entrancy, no overwriting `expires_at_ms` without `renew()`).
2. **Stale Release Protection**:
   - Suppose `owner_A` held `token=1`, paused, lost the lease after cooldown to `owner_B` (`token=2`), and later `owner_A` calls `release(lock_key, "owner_A", fencing_token=1, ...)` OR suppose `owner_A` itself re-acquired `token=2` and an old process of `owner_A` calls `release(lock_key, "owner_A", fencing_token=1, ...)`.
   - Checking `cur.fencing_token == fencing_token` BEFORE `cur.owner_id == owner_id` guarantees that the stale `token=1` call raises `StaleTokenError` and leaves `token=2` untouched!
3. **Cooldown Boundary on Reclaim**:
   - If `owner_A`'s lease expired at `expires_at_ms = 15_000` with `reacquire_cooldown_ms = 1_000`:
     - `acquire(..., coord_now_ms=15_999)` -> returns `None` (cooldown not finished).
     - `acquire(..., coord_now_ms=16_000)` -> appends `EXPIRE(token=1)` and `GRANT(token=2)`, returning `Lease(token=2)`.
