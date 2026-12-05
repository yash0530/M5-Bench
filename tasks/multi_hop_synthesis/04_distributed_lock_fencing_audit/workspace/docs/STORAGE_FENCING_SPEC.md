# Storage Backend Fencing & Atomicity Specification

**Status:** Normative  
**Applies to:** `src/bastion_lease/storage.py`

## 1. Per-Lock High-Watermark Fencing

`FencedStorageEngine` stores versioned key-value pairs partitioned under `lock_key` (each item identified by `(lock_key, key)` -> `StoredValue(value, version, last_token)`).

For every `lock_key`, the storage engine maintains a single monotonic integer watermark:
`high_watermark_token[lock_key]: int` (default `0`).

### 1.1 Watermark Enforcement Rule

For **every** mutating operation (`fenced_write`, `fenced_delete`, `fenced_cas`, `fenced_batch_write`) carrying `fencing_token: int`:
1. Require `fencing_token > 0` (else raise `StaleTokenError("fencing_token must be positive")`).
2. Compare against **the `lock_key`-wide watermark** `hwm = self._high_watermark.get(lock_key, 0)` (NEVER per-key `last_token`!):
   - If `fencing_token < hwm`: immediately raise `StaleTokenError`!
   - Even if `key` has never been written before (or was written by `token=1` while `token=2` wrote a *different* key under the same `lock_key`), `hwm` is `2`, so `token=1` MUST be rejected on **every** key under `lock_key`!
3. If `fencing_token >= hwm`:
   - `fencing_token` is accepted; advance `self._high_watermark[lock_key] = fencing_token` upon commit!

## 2. Operation Semantics & Precondition Ordering

### 2.1 `fenced_cas(lock_key, key, expected_version, new_value, fencing_token)`

Precondition check order is strictly:
1. **Fencing check FIRST**: if `fencing_token < hwm`, raise `StaleTokenError` (a stale zombie MUST get `StaleTokenError`, never `CasConflictError`, and MUST NOT advance `hwm`!).
2. **Version check SECOND**: let `cur_version = cur.version if cur is not None else 0`. If `cur_version != expected_version`, raise `CasConflictError`.
   - Note: even when `CasConflictError` is raised by a valid current token (`fencing_token > hwm`), should `hwm` advance? Only advance `hwm` on committed writes (or `advance_barrier`), keeping failed CAS side-effect free!
3. **Commit**: write `StoredValue(value=new_value, version=cur_version + 1, last_token=fencing_token)`, advance `hwm = fencing_token`, append `WALRecordType.STORAGE_COMMIT` (if WAL attached), and return the new `StoredValue`.

### 2.2 `fenced_batch_write(lock_key, ops: tuple[BatchWriteOp, ...], fencing_token)`

A multi-key batch under `lock_key` MUST be **all-or-nothing atomic**:
1. Validate `fencing_token >= hwm` first (else `StaleTokenError`).
2. Validate **all** `BatchWriteOp` preconditions in memory before mutating any key:
   - Each op has `op_type` (`"PUT"` or `"DELETE"` or `"CAS"`), `key`, `value`, `expected_version`.
   - Duplicate keys within the same batch are either applied sequentially against a staged copy of affected keys or validated against staged state so every precondition is checked before committing to `self._data`!
   - If **any** op in the batch raises `CasConflictError` or `InvalidStorageOpError`, **zero** keys in `self._data` may be modified and `hwm` remains unchanged!
3. On full validation success, commit all staged key updates atomically, set `hwm = fencing_token`, and append a single `WALRecordType.STORAGE_COMMIT` record.

### 2.3 `advance_barrier(lock_key, fencing_token)`

When a new owner acquires `fencing_token` and wishes to fence out stale zombies before writing any key, `advance_barrier(lock_key, fencing_token)`:
- Rejects `fencing_token < hwm` with `StaleTokenError`.
- Sets `self._high_watermark[lock_key] = fencing_token` and appends `WALRecordType.STORAGE_BARRIER` to the storage WAL so the barrier survives crash recovery!

## 3. Per-Lock Isolation & Version Monotonicity

- `high_watermark_token[lock_key]` is strictly scoped by `lock_key`: advancing the watermark on `"shard-A"` to `5` does **not** reject `token=1` on `"shard-B"`.
- Key versions (`StoredValue.version`) start at `1` on initial creation (`PUT` or `CAS` with `expected_version=0`) and increment by `1` on each committed update.
- If a key is deleted via `fenced_delete` (or `BatchWriteOp("DELETE", ...)`), a subsequent `CAS` creating that key again expects `expected_version=0`.
- Crucially, deleting every key under `lock_key` MUST NOT erase or reset `self._high_watermark[lock_key]`!
