# BastionLease

**BastionLease** is an offline-deterministic distributed lock manager and fenced storage verifier. It coordinates bounded-skew leases, WAL-backed monotonic fencing tokens, linearizable storage write watermarks, and crash-recovery audit verification.

## Layout

```text
docs/
  ARCHITECTURE.md             End-to-end coordinator -> storage -> WAL architecture
  CLOCK_SKEW_AND_GRACE_SPEC.md Asymmetric holder/coordinator clock-skew & cooldown math
  LEASE_PROTOCOL_SPEC.md      Lease acquire, renew, release, and monotonic token rules
  STORAGE_FENCING_SPEC.md     Per-lock high-watermark fencing, CAS ordering, atomic batches
  CRASH_RECOVERY_ADR.md       ADR-022: WAL crash recovery, epoch fencing, invariant audit
  OPERATIONS_RUNBOOK.md       Split-brain postmortems & deterministic replay procedures
specs/
  cluster_bounds.json         Clock skew, cooldown grace bounds, default TTLs, recovery limits
  fencing_scenarios.json      Reference lease/split-brain audit fixtures for validation
src/bastion_lease/
  models.py                   [protected] Frozen Lease, WALRecord, WriteOp, and AuditReport types
  errors.py                   Domain exceptions
  wal.py                      [protected] Append-only checksummed Write-Ahead Log (WAL)
  audit.py                    [protected] Split-brain & linearizability history invariant checker
  telemetry.py                [protected] Canonical lease/write SHA-256 trace digest generator
  loader.py                   JSON spec loaders
  clock.py                    Clock-skew holder safety & coordinator cooldown reclaim math
  lease_manager.py            Distributed lease coordinator with monotonic fencing tokens
  storage.py                  Fenced key-value storage backend with per-lock watermarks & CAS
  recovery.py                 Crash-recovery WAL replayer for coordinator & storage nodes
tests/
  test_smoke_clock.py         [protected] Basic clock-skew and renewal boundary smoke tests
  test_smoke_leases.py        [protected] Basic lease acquire/renew/release smoke tests
  test_smoke_storage.py       [protected] Basic fenced storage write/CAS smoke tests
  test_smoke_recovery.py      [protected] Basic WAL crash recovery & audit smoke tests
```

## Running Tests

```bash
pytest -q
```
