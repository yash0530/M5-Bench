"""Append-only checksummed Write-Ahead Log (WAL) for BastionLease.

Protected persistence module: computes canonical SHA-256 digests per record
and enforces sequential ordering.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .errors import RecoveryCorruptionError
from .models import WALRecord, WALRecordType


def compute_wal_record_digest(
    seq: int,
    record_type: WALRecordType,
    lock_key: str,
    fencing_token: int,
    epoch: int,
    timestamp_ms: int,
    owner_id: str | None,
    expires_at_ms: int | None,
    payload: tuple[tuple[str, str, Any], ...],
) -> str:
    body = {
        "seq": seq,
        "record_type": record_type.value,
        "lock_key": lock_key,
        "fencing_token": fencing_token,
        "epoch": epoch,
        "timestamp_ms": timestamp_ms,
        "owner_id": owner_id,
        "expires_at_ms": expires_at_ms,
        "payload": [list(item) for item in payload],
    }
    raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class WriteAheadLog:
    """In-memory durable append-only WAL with SHA-256 per-record integrity."""

    def __init__(self) -> None:
        self._records: list[WALRecord] = []

    def append(
        self,
        record_type: WALRecordType,
        lock_key: str,
        fencing_token: int,
        epoch: int,
        timestamp_ms: int,
        *,
        owner_id: str | None = None,
        expires_at_ms: int | None = None,
        payload: tuple[tuple[str, str, Any], ...] = (),
    ) -> WALRecord:
        seq = len(self._records) + 1
        digest = compute_wal_record_digest(
            seq,
            record_type,
            lock_key,
            fencing_token,
            epoch,
            timestamp_ms,
            owner_id,
            expires_at_ms,
            payload,
        )
        rec = WALRecord(
            seq=seq,
            record_type=record_type,
            lock_key=lock_key,
            fencing_token=fencing_token,
            epoch=epoch,
            timestamp_ms=timestamp_ms,
            owner_id=owner_id,
            expires_at_ms=expires_at_ms,
            payload=payload,
            record_digest=digest,
        )
        self._records.append(rec)
        return rec

    def records(self) -> tuple[WALRecord, ...]:
        return tuple(self._records)

    def verify_integrity(self) -> None:
        for idx, rec in enumerate(self._records, start=1):
            if rec.seq != idx:
                raise RecoveryCorruptionError(f"WAL sequence gap at {idx}: got {rec.seq}")
            expected = compute_wal_record_digest(
                rec.seq,
                rec.record_type,
                rec.lock_key,
                rec.fencing_token,
                rec.epoch,
                rec.timestamp_ms,
                rec.owner_id,
                rec.expires_at_ms,
                rec.payload,
            )
            if rec.record_digest != expected:
                raise RecoveryCorruptionError(f"WAL digest mismatch at seq={rec.seq}")
