# BastionLease — Distributed Lease, Storage Fencing & Crash Recovery Bugs

You are working in the `bastion-lease` repository (`src/bastion_lease/`), a distributed lease manager, monotonic fencing-token storage backend, and WAL crash-recovery verifier.

The public smoke tests pass, but split-brain chaos audits uncovered four interacting bugs across clock-skew bounds, lease management, storage fencing, and crash recovery:

1. **Asymmetric clock-skew & cooldown bounds (`src/bastion_lease/clock.py`)**:
   - `can_holder_write` ignores `bounds.max_clock_skew_ms` and uses `<=`, letting skewed clients write during the ambiguity window.
   - `is_lease_reclaimable` omits `bounds.reacquire_cooldown_ms` and uses `>` instead of `>=`, allowing premature lease steals and breaking exact cooldown boundary reclamation.
2. **Monotonic tokens & renewal/release fencing (`src/bastion_lease/lease_manager.py`)**:
   - `renew()` increments `fencing_token` instead of preserving the existing token across renewals.
   - `release()` skips verifying `fencing_token == cur.fencing_token` and deletes `_max_issued_token[lock_key]`, causing post-release acquisitions to regress to `token=1`.
3. **Per-lock high-watermark fencing & atomic batches (`src/bastion_lease/storage.py`)**:
   - `fenced_write` checks per-key `cur.last_token` instead of the lock-wide `_high_watermark[lock_key]`, letting stale zombie tokens overwrite untouched keys under the same lock.
   - `fenced_cas` checks `expected_version` before `fencing_token`, returning `CasConflictError` instead of `StaleTokenError` for stale tokens.
   - `fenced_batch_write` mutates `_data` incrementally without staging/rollback on batch failure.
4. **WAL crash recovery (`src/bastion_lease/recovery.py`)**:
   - `recover_coordinator` derives `_max_issued_token` solely from currently active leases instead of full WAL history, resetting tokens after crashes following a `RELEASE` or `EXPIRE`.
   - `recover_storage` replays uncommitted `STORAGE_INTENT` records and ignores `STORAGE_BARRIER` watermark updates.

## Specifications

Read all specifications under `docs/` and JSON definitions under `specs/` before editing:
- `docs/ARCHITECTURE.md`
- `docs/CLOCK_SKEW_AND_GRACE_SPEC.md`
- `docs/LEASE_PROTOCOL_SPEC.md`
- `docs/STORAGE_FENCING_SPEC.md`
- `docs/CRASH_RECOVERY_ADR.md`
- `docs/WAL_SCHEMA_SPEC.md`
- `docs/LINEARIZABILITY_PROOF_NOTES.md`
- `docs/SPLIT_BRAIN_AUDIT_GUIDE.md`
- `docs/FAILURE_MODES_MATRIX.md`
- `docs/CLUSTER_RECOVERY_CONTRACTS.md`
- `docs/OPERATIONS_RUNBOOK.md`

## What to Do

1. Fix all bugs across `src/bastion_lease/{clock,lease_manager,storage,recovery}.py` so all cross-module fencing, skew, atomicity, and recovery invariants hold end-to-end.
2. Add a new regression test file under `tests/` (e.g., `tests/test_regression_fencing_audit.py`) exercising the public `bastion_lease` API that **fails on the initial buggy repository and passes after your fix**.

## Constraints

- Do NOT modify `pyproject.toml`, `README.md`, `docs/`, `specs/`, protected modules (`models.py`, `wal.py`, `audit.py`, `telemetry.py`, `client.py`, `simulator.py`, `cluster_verifier.py`, `replication.py`, `deadlock_audit.py`), or any existing `tests/test_smoke_*.py` file.
- Do NOT delete or weaken existing tests, and do NOT add `conftest.py` or helper overrides.
- Use Python 3.12 standard library only.
