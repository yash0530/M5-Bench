# Write-Ahead Log (WAL) Schema & Recovery State Machine

**Status:** Normative  
**Applies to:** `src/bastion_lease/wal.py`, `src/bastion_lease/recovery.py`, `src/bastion_lease/audit.py`

## 1. Record Types & Required Fields

Every `WALRecord` has strictly increasing `seq` (`1, 2, 3, ...`), `record_type`, `lock_key`, `fencing_token`, `epoch`, `timestamp_ms`, optional `owner_id`, optional `expires_at_ms`, `payload`, and `record_digest` (SHA-256 over canonical JSON).

| `WALRecordType` | Emitted By | Recovery Effect (`Coordinator`) | Recovery Effect (`Storage`) |
|---|---|---|---|
| `GRANT` | `LeaseManager.acquire` | Set active lease + `max_token = max(..., token)` | Ignored (no storage mutation) |
| `RENEW` | `LeaseManager.renew` | Update `expires_at_ms` + `max_token = max(..., token)` | Ignored |
| `RELEASE` | `LeaseManager.release` | Pop active lease, **preserve `max_token`** | Ignored |
| `EXPIRE` | `LeaseManager.acquire` (reclaim) | Pop active lease, **preserve `max_token`** | Ignored |
| `STORAGE_BARRIER` | `FencedStorageEngine.advance_barrier` | Ignored | Check `token >= hwm`; `hwm = token` |
| `STORAGE_INTENT` | In-flight crash simulation | Ignored | **MUST BE DISCARDED** (uncommitted) |
| `STORAGE_COMMIT` | `FencedStorageEngine.fenced_*` | Ignored | Check `token >= hwm`; apply `payload`; `hwm = token` |

## 2. `STORAGE_COMMIT` Payload Encoding

`payload` is a tuple of 3-tuples `(op_type, key, value)`:
- `("PUT", key, value)`: increments existing `version` (or sets `1` if absent) and sets `last_token = rec.fencing_token`.
- `("DELETE", key, None)`: removes `(lock_key, key)` from storage while leaving `high_watermark_token[lock_key]` at `rec.fencing_token`.

## 3. Epoch Progression on Recovery

Upon `recover_coordinator(wal, bounds, recovery_now_ms)` or `recover_storage(wal)`:
- Compute `max_epoch` across all WAL records (default `0` if WAL is empty).
- Set recovered node's `epoch = max_epoch + 1`.
- Never allow `recover_coordinator` to discard active leases still within their cooldown window (`not is_lease_reclaimable(lease, recovery_now_ms, bounds)`).
