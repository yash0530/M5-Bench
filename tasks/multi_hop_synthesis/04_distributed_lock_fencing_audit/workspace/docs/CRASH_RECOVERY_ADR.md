# ADR-022: WAL Crash Recovery, Epoch Fencing & Split-Brain Audit

- **Date:** 2026-08-19
- **Status:** Accepted
- **Owners:** Distributed Consensus & Storage Reliability Team

## Context

When a lease coordinator or fenced storage node crashes and restarts from its `WriteAheadLog`, subtle replay bugs can allow fencing tokens to regress (`next_fencing_token` reset to `1`), uncommitted WAL intents to leak into storage, or cooled-down leases to be stolen prematurely.

## Decision

1. **Coordinator Crash Recovery (`recover_coordinator(wal, bounds, recovery_now_ms)`)**:
   - Replay all coordinator WAL records (`GRANT`, `RENEW`, `RELEASE`, `EXPIRE`) in strict `seq` order:
     - Maintain `max_issued_token[lock_key] = max(max_issued_token[lock_key], rec.fencing_token)` across **ALL** historical records (`GRANT`, `RENEW`, `RELEASE`, `EXPIRE`) — never compute `next_token` from `len(active_leases)`!
     - On `GRANT`: set active lease for `lock_key` (`expires_at_ms = rec.expires_at_ms`, `fencing_token = rec.fencing_token`, `coordinator_epoch = rec.epoch`).
     - On `RENEW`: update active lease's `expires_at_ms` (preserving `fencing_token`).
     - On `RELEASE` or `EXPIRE`: clear active lease for `lock_key` (keeping `max_issued_token[lock_key]` intact!).
   - After replay:
     - Set `new_epoch = max_seen_epoch + 1`.
     - Retain any active leases whose `not is_lease_reclaimable(lease, recovery_now_ms, bounds)` so the cooldown window is respected across restarts!
     - Any active lease that IS already reclaimable at `recovery_now_ms` may be lazily expired on the next `acquire()` (or eagerly expired during recovery with an `EXPIRE` WAL record, still keeping `max_issued_token[lock_key]` monotonically intact!).

2. **Storage Crash Recovery (`recover_storage(wal)`)**:
   - Replay WAL records in strict `seq` order:
     - Ignore `STORAGE_INTENT` (uncommitted/in-flight writes that crashed before `STORAGE_COMMIT`)!
     - For `STORAGE_BARRIER`: enforce `rec.fencing_token >= hwm` (raise `RecoveryCorruptionError` if a committed barrier regresses) and set `hwm = max(hwm, rec.fencing_token)`.
     - For `STORAGE_COMMIT`: enforce `rec.fencing_token >= hwm` (raise `RecoveryCorruptionError` if a committed write violated fencing!), apply all key mutations in the commit payload atomically, and set `hwm = rec.fencing_token`.
   - Crucially: `high_watermark_token[lock_key]` MUST survive even if every key under `lock_key` was deleted via `DELETE`!

3. **End-to-End Client Guarded Write Flow**:
   - A client helper `execute_fenced_write(client_clock_ms, lease, storage, ...)` MUST:
     1. Check `clock.can_holder_write(lease, client_clock_ms, bounds)` (raise `ClientLeaseUnsafeError` if unsafe!).
     2. Submit write to `storage` with `lease.fencing_token`.
