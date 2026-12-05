# BastionLease Architecture

BastionLease models the classic distributed fencing architecture: a `LeaseManager` coordinator issues leases carrying strictly monotonic `fencing_token`s, and a `FencedStorageEngine` enforces those tokens against a durable per-lock `high_watermark_token` so delayed zombie writes cannot corrupt committed state.

## Architecture Diagram

```text
Client Holder ──(client_now_ms + max_clock_skew_ms < expires_at_ms?)──► clock.py
      │                                                                      │
      ├─► acquire / renew / release ──► lease_manager.py ──► wal.py (append) ┤
      │                                                                      │
      └─► write / cas / batch       ──► storage.py       ──► wal.py (commit) ┘
                                              │
                         Crash & Restart ─────┴───► recovery.py ──► audit.py
```

## Module Ownership

- **`models.py` (protected)**: Defines `ClusterBounds`, `Lease`, `WALRecord`, `WALRecordType`, `StoredValue`, `BatchWriteOp`, `RecoveredClusterState`, and `SplitBrainAuditReport`.
- **`wal.py` (protected)**: Provides an append-only log with per-record SHA-256 integrity digests (`record_digest`) and sequence numbers.
- **`audit.py` (protected)**: Independently audits histories of lease grants and storage commits for overlapping active leases, non-monotonic tokens, or accepted stale writes.
- **`telemetry.py` (protected)**: Produces deterministic SHA-256 digests over recovered cluster state and committed storage snapshots.
- **`clock.py`**: Encapsulates asymmetric holder write safety vs coordinator cooldown reclamation.
- **`lease_manager.py`**: Manages per-`lock_key` active leases, strictly monotonic `next_fencing_token`, and WAL persistence.
- **`storage.py`**: Implements `fenced_write`, `fenced_delete`, `fenced_cas`, `fenced_batch_write`, and `advance_barrier` against `high_watermark_token[lock_key]`.
- **`recovery.py`**: Reconstructs `LeaseManager` and `FencedStorageEngine` state from a `WriteAheadLog` after coordinator or storage node crashes.
- **`client.py` / `simulator.py` / `cluster_verifier.py` / `replication.py` / `deadlock_audit.py` (protected)**: Skew-guarded client helpers, deterministic timeline simulator, cross-node consistency verifier, follower log-shipping parity check, and lock-order inversion analyzer.

## Cross-Module Invariant Matrix

| Invariant | Source Spec | Enforcing Module(s) |
|---|---|---|
| `client_now + max_clock_skew_ms < expires_at_ms` | `CLOCK_SKEW_AND_GRACE_SPEC.md` | `clock.py`, `client.py` |
| `coord_now >= expires_at_ms + reacquire_cooldown_ms` | `CLOCK_SKEW_AND_GRACE_SPEC.md` | `clock.py`, `lease_manager.py`, `audit.py` |
| Token unchanged on `renew()`, strictly monotonic on `acquire()` | `LEASE_PROTOCOL_SPEC.md` | `lease_manager.py`, `recovery.py` |
| `release()` & `renew()` require `fencing_token == cur.fencing_token` | `LEASE_PROTOCOL_SPEC.md` | `lease_manager.py` |
| Per-lock `high_watermark_token` enforced before CAS version checks | `STORAGE_FENCING_SPEC.md` | `storage.py` |
| Atomic all-or-nothing multi-key `fenced_batch_write` | `STORAGE_FENCING_SPEC.md` | `storage.py` |
| Replay `STORAGE_COMMIT` & `STORAGE_BARRIER`, discard `STORAGE_INTENT` | `CRASH_RECOVERY_ADR.md` | `recovery.py`, `replication.py` |
