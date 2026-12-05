"""Independent split-brain & monotonic fencing WAL history auditor.

Protected verification module: inspects a WriteAheadLog against ClusterBounds
to detect overlapping active leases, premature cooldown steals, or non-monotonic tokens.
"""
from __future__ import annotations

from .models import ClusterBounds, SplitBrainAuditReport, WALRecordType
from .wal import WriteAheadLog


def audit_wal_history(wal: WriteAheadLog, bounds: ClusterBounds) -> SplitBrainAuditReport:
    """Verify monotonic tokens, cooldown separation, and storage fencing in WAL."""
    wal.verify_integrity()
    violations: list[str] = []

    max_token: dict[str, int] = {}
    active_grant: dict[str, tuple[str, int, int]] = {}  # lock_key -> (owner_id, token, expires_at_ms)
    storage_hwm: dict[str, int] = {}

    for rec in wal.records():
        lk = rec.lock_key
        if rec.record_type is WALRecordType.GRANT:
            prev_max = max_token.get(lk, 0)
            if rec.fencing_token <= prev_max:
                violations.append(
                    f"seq={rec.seq} {lk}: non-monotonic GRANT token {rec.fencing_token} <= {prev_max}"
                )
            if lk in active_grant:
                prev_owner, prev_tok, prev_exp = active_grant[lk]
                if rec.timestamp_ms < prev_exp + bounds.reacquire_cooldown_ms:
                    violations.append(
                        f"seq={rec.seq} {lk}: split-brain GRANT to {rec.owner_id} before cooldown "
                        f"({rec.timestamp_ms} < {prev_exp + bounds.reacquire_cooldown_ms})"
                    )
                else:
                    violations.append(
                        f"seq={rec.seq} {lk}: GRANT without prior EXPIRE/RELEASE of {prev_owner} token={prev_tok}"
                    )
            max_token[lk] = max(prev_max, rec.fencing_token)
            active_grant[lk] = (rec.owner_id or "", rec.fencing_token, rec.expires_at_ms or 0)

        elif rec.record_type is WALRecordType.RENEW:
            if lk not in active_grant:
                violations.append(f"seq={rec.seq} {lk}: RENEW without active lease")
            else:
                prev_owner, prev_tok, prev_exp = active_grant[lk]
                if rec.fencing_token != prev_tok:
                    violations.append(
                        f"seq={rec.seq} {lk}: RENEW changed token {prev_tok} -> {rec.fencing_token}"
                    )
                if rec.owner_id != prev_owner:
                    violations.append(f"seq={rec.seq} {lk}: RENEW owner mismatch")
                if rec.timestamp_ms >= prev_exp:
                    violations.append(f"seq={rec.seq} {lk}: RENEW after expiry")
                active_grant[lk] = (prev_owner, prev_tok, rec.expires_at_ms or prev_exp)

        elif rec.record_type is WALRecordType.RELEASE:
            if lk not in active_grant:
                violations.append(f"seq={rec.seq} {lk}: RELEASE without active lease")
            else:
                prev_owner, prev_tok, _ = active_grant[lk]
                if rec.fencing_token != prev_tok or rec.owner_id != prev_owner:
                    violations.append(f"seq={rec.seq} {lk}: RELEASE token/owner mismatch")
                active_grant.pop(lk, None)

        elif rec.record_type is WALRecordType.EXPIRE:
            if lk not in active_grant:
                violations.append(f"seq={rec.seq} {lk}: EXPIRE without active lease")
            else:
                _, _, prev_exp = active_grant[lk]
                if rec.timestamp_ms < prev_exp + bounds.reacquire_cooldown_ms:
                    violations.append(f"seq={rec.seq} {lk}: EXPIRE before cooldown")
                active_grant.pop(lk, None)

        elif rec.record_type in (WALRecordType.STORAGE_COMMIT, WALRecordType.STORAGE_BARRIER):
            hwm = storage_hwm.get(lk, 0)
            if rec.fencing_token < hwm:
                violations.append(
                    f"seq={rec.seq} {lk}: storage accepted stale token {rec.fencing_token} < {hwm}"
                )
            else:
                storage_hwm[lk] = rec.fencing_token

    return SplitBrainAuditReport(
        ok=not violations,
        violations=tuple(violations),
        max_token_by_lock=max_token,
        total_wal_records=len(wal.records()),
    )
