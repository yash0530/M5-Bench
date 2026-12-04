"""Integrity-checked aggregate snapshot store."""
from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from .errors import SnapshotIntegrityError
from .models import SnapshotRecord


def compute_snapshot_digest(
    *,
    stream_id: str,
    aggregate_version: int,
    schema_version: int,
    state: dict[str, Any],
    recent_command_ids: tuple[str, ...],
) -> str:
    payload = {
        "stream_id": stream_id,
        "aggregate_version": aggregate_version,
        "schema_version": schema_version,
        "state": state,
        "recent_command_ids": list(recent_command_ids),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(b"SNAP\x00" + raw).hexdigest()


class InMemorySnapshotStore:
    """Stores latest SnapshotRecord per stream with SHA-256 verification."""

    def __init__(self) -> None:
        self._records: dict[str, SnapshotRecord] = {}

    def save(
        self,
        *,
        stream_id: str,
        aggregate_version: int,
        schema_version: int,
        state: dict[str, Any],
        recent_command_ids: tuple[str, ...] = (),
    ) -> SnapshotRecord:
        copied_state = copy.deepcopy(state)
        cmds = tuple(recent_command_ids)
        digest = compute_snapshot_digest(
            stream_id=stream_id,
            aggregate_version=aggregate_version,
            schema_version=schema_version,
            state=copied_state,
            recent_command_ids=cmds,
        )
        rec = SnapshotRecord(
            stream_id=stream_id,
            aggregate_version=aggregate_version,
            schema_version=schema_version,
            state=copied_state,
            recent_command_ids=cmds,
            state_digest=digest,
        )
        self._records[stream_id] = rec
        return rec

    def put_raw(self, record: SnapshotRecord) -> None:
        """Store a pre-constructed SnapshotRecord (e.g. migrated/tampered fixture)."""
        self._records[record.stream_id] = record

    def load(self, stream_id: str) -> SnapshotRecord | None:
        rec = self._records.get(stream_id)
        if rec is None:
            return None
        expected = compute_snapshot_digest(
            stream_id=rec.stream_id,
            aggregate_version=rec.aggregate_version,
            schema_version=rec.schema_version,
            state=rec.state,
            recent_command_ids=rec.recent_command_ids,
        )
        if rec.state_digest != expected:
            raise SnapshotIntegrityError(f"snapshot digest mismatch for stream {stream_id!r}")
        return SnapshotRecord(
            stream_id=rec.stream_id,
            aggregate_version=rec.aggregate_version,
            schema_version=rec.schema_version,
            state=copy.deepcopy(rec.state),
            recent_command_ids=rec.recent_command_ids,
            state_digest=rec.state_digest,
        )

    def delete(self, stream_id: str) -> None:
        self._records.pop(stream_id, None)
