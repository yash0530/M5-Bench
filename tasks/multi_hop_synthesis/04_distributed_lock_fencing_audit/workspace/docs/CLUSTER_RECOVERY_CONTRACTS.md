# Cluster Recovery & Multi-Node Contracts

This contract supplement defines exact behavioral requirements across coordinator restart, storage follower replication, and WAL history verification.

## 1. Coordinator Recovery Boundary Rules

When `recover_coordinator(wal, bounds, recovery_now_ms)` replays `WALRecord`s:
1. **Complete Token History**:
   - Every `GRANT`, `RENEW`, `RELEASE`, and `EXPIRE` record updates `max_issued_token[rec.lock_key] = max(max_issued_token.get(rec.lock_key, 0), rec.fencing_token)`.
   - Even if a lock has zero active leases at crash time, `max_issued_token[lock_key]` MUST reflect the highest token ever granted for `lock_key`.
2. **Active Lease Preservation During Cooldown**:
   - Suppose `lease` was active at crash time with `expires_at_ms = 15_000` and `reacquire_cooldown_ms = 1_000`.
   - If `recovery_now_ms = 15_500`, `is_lease_reclaimable(lease, 15_500, bounds)` is `False`: the recovered coordinator MUST keep `lease` in `active_leases` until `16_000` so a new client cannot steal it prematurely after failover!
   - If `recovery_now_ms = 16_000`, `lease` IS reclaimable: either keep it in `active_leases` (so the next `acquire()` emits `EXPIRE` cleanly and grants `token + 1`) or emit `EXPIRE` during recovery while keeping `max_issued_token` intact. Keeping it in `active_leases` for lazy expiration on `acquire()` ensures `recover_coordinator()` does not mutate `wal` unexpectedly during read-only inspection!

## 2. Storage Recovery & Barrier Persistence Rules

When `recover_storage(wal)` replays `WALRecord`s:
1. **Commit-Only Replay**:
   - Only `WALRecordType.STORAGE_COMMIT` and `WALRecordType.STORAGE_BARRIER` mutate recovered state (`_data` and `_high_watermark`).
   - `WALRecordType.STORAGE_INTENT` MUST be ignored completely (represents an un-fsynced/uncommitted write interrupted by node crash).
2. **Monotonicity Verification**:
   - If any `STORAGE_COMMIT` or `STORAGE_BARRIER` record has `rec.fencing_token < hwm[rec.lock_key]`, `recover_storage` MUST raise `RecoveryCorruptionError`.
3. **Watermark Durability Across Deletes**:
   - A `DELETE` inside `STORAGE_COMMIT` removes `(lock_key, key)` from `_data` while setting `hwm[lock_key] = rec.fencing_token`.
   - `recover_storage` MUST preserve `hwm[lock_key]` even when `_data` contains zero remaining keys for `lock_key`.

## 3. Follower Replication Parity (`replication.py`)

`verify_primary_follower_parity()` asserts that `primary_storage` and a freshly recovered `recover_storage(wal)` produce byte-for-byte identical `high_watermarks` and `storage_digest` (SHA-256). Any bug in `storage.py` (such as mutating `_data` on a failed batch or leaking uncommitted state) or `recovery.py` (such as applying `STORAGE_INTENT` or dropping `STORAGE_BARRIER`) breaks parity immediately.

## 4. Two-Phase Validation & Staged Rollback Contract

In `fenced_batch_write(lock_key, ops, fencing_token)`:
1. Validate `fencing_token > 0` and `fencing_token >= self._high_watermark.get(lock_key, 0)` (else `StaleTokenError`).
2. Validate `ops` is non-empty (else `InvalidStorageOpError`).
3. Maintain a per-batch local dictionary `staged: dict[str, StoredValue | None] = {}`:
   - To look up key `k` during validation, check `staged[k]` if `k in staged` else `self._data.get((lock_key, k))`.
   - Thus a batch containing `(PUT("x", "a"), CAS("x", expected_version=1, value="b"), CAS("y", expected_version=5, value="c"))` validates sequentially against `staged`: `"x"` advances to `version=1` inside `staged`, passes `CAS("x", 1)`, and then fails on `CAS("y", 5)` raising `CasConflictError` **without touching `self._data` or `self._high_watermark` or `self.wal`!**
4. Only after the entire `ops` loop succeeds without exception: apply `staged` to `self._data`, update `self._high_watermark[lock_key] = fencing_token`, and append a single `STORAGE_COMMIT` WAL record.
