"""Fenced key-value storage backend with per-lock watermarks, CAS, and atomic batches."""
from __future__ import annotations

from typing import Any

from .errors import CasConflictError, InvalidStorageOpError, StaleTokenError
from .models import BatchWriteOp, StoredValue, WALRecordType
from .wal import WriteAheadLog


class FencedStorageEngine:
    """In-memory fenced KV store enforcing monotonic per-lock fencing tokens."""

    def __init__(
        self,
        wal: WriteAheadLog | None = None,
        *,
        epoch: int = 1,
        initial_data: dict[tuple[str, str], StoredValue] | None = None,
        initial_watermarks: dict[str, int] | None = None,
    ) -> None:
        self.wal = wal
        self.epoch = epoch
        self._data: dict[tuple[str, str], StoredValue] = dict(initial_data or {})
        self._high_watermark: dict[str, int] = dict(initial_watermarks or {})

    def high_watermark(self, lock_key: str) -> int:
        return self._high_watermark.get(lock_key, 0)

    def high_watermarks_snapshot(self) -> dict[str, int]:
        return dict(self._high_watermark)

    def data_snapshot(self) -> dict[tuple[str, str], StoredValue]:
        return dict(self._data)

    def read(self, lock_key: str, key: str) -> StoredValue | None:
        return self._data.get((lock_key, key))

    def _require_fresh_token(self, lock_key: str, fencing_token: int) -> None:
        if fencing_token <= 0:
            raise StaleTokenError("fencing_token must be positive")
        hwm = self._high_watermark.get(lock_key, 0)
        if fencing_token < hwm:
            raise StaleTokenError(f"stale token {fencing_token} < high watermark {hwm}")

    def advance_barrier(self, lock_key: str, fencing_token: int, timestamp_ms: int = 0) -> int:
        """Advance the per-lock fencing watermark without mutating keys."""
        self._require_fresh_token(lock_key, fencing_token)
        self._high_watermark[lock_key] = fencing_token
        if self.wal is not None:
            self.wal.append(WALRecordType.STORAGE_BARRIER, lock_key, fencing_token, self.epoch, timestamp_ms)
        return fencing_token

    def fenced_write(
        self,
        lock_key: str,
        key: str,
        value: Any,
        fencing_token: int,
        timestamp_ms: int = 0,
    ) -> StoredValue:
        """Write `(lock_key, key)` if `fencing_token >= high_watermark[lock_key]`."""
        self._require_fresh_token(lock_key, fencing_token)
        cur = self._data.get((lock_key, key))
        new_ver = (cur.version + 1) if cur is not None else 1
        sv = StoredValue(value=value, version=new_ver, last_token=fencing_token)
        self._data[(lock_key, key)] = sv
        self._high_watermark[lock_key] = fencing_token
        if self.wal is not None:
            self.wal.append(
                WALRecordType.STORAGE_COMMIT,
                lock_key,
                fencing_token,
                self.epoch,
                timestamp_ms,
                payload=(("PUT", key, value),),
            )
        return sv

    def fenced_delete(
        self,
        lock_key: str,
        key: str,
        fencing_token: int,
        timestamp_ms: int = 0,
    ) -> bool:
        """Delete `(lock_key, key)` if `fencing_token >= high_watermark[lock_key]`."""
        self._require_fresh_token(lock_key, fencing_token)
        existed = (lock_key, key) in self._data
        self._data.pop((lock_key, key), None)
        self._high_watermark[lock_key] = fencing_token
        if self.wal is not None:
            self.wal.append(
                WALRecordType.STORAGE_COMMIT,
                lock_key,
                fencing_token,
                self.epoch,
                timestamp_ms,
                payload=(("DELETE", key, None),),
            )
        return existed

    def fenced_cas(
        self,
        lock_key: str,
        key: str,
        expected_version: int,
        new_value: Any,
        fencing_token: int,
        timestamp_ms: int = 0,
    ) -> StoredValue:
        """Compare-and-swap guarded by per-lock fencing token BEFORE version check."""
        self._require_fresh_token(lock_key, fencing_token)
        cur = self._data.get((lock_key, key))
        cur_ver = cur.version if cur is not None else 0
        if cur_ver != expected_version:
            raise CasConflictError(f"expected version {expected_version}, got {cur_ver}")
        sv = StoredValue(value=new_value, version=cur_ver + 1, last_token=fencing_token)
        self._data[(lock_key, key)] = sv
        self._high_watermark[lock_key] = fencing_token
        if self.wal is not None:
            self.wal.append(
                WALRecordType.STORAGE_COMMIT,
                lock_key,
                fencing_token,
                self.epoch,
                timestamp_ms,
                payload=(("PUT", key, new_value),),
            )
        return sv

    def fenced_batch_write(
        self,
        lock_key: str,
        ops: tuple[BatchWriteOp, ...],
        fencing_token: int,
        timestamp_ms: int = 0,
    ) -> dict[str, StoredValue | None]:
        """Execute a multi-key batch atomically under `fencing_token`."""
        self._require_fresh_token(lock_key, fencing_token)
        if not ops:
            raise InvalidStorageOpError("batch ops must be non-empty")

        staged: dict[str, StoredValue | None] = {}
        results: dict[str, StoredValue | None] = {}
        wal_payload: list[tuple[str, str, Any]] = []

        def _get_cur(k: str) -> StoredValue | None:
            if k in staged:
                return staged[k]
            return self._data.get((lock_key, k))

        for op in ops:
            if op.op_type == "PUT":
                cur = _get_cur(op.key)
                sv = StoredValue(op.value, (cur.version + 1) if cur else 1, fencing_token)
                staged[op.key] = sv
                results[op.key] = sv
                wal_payload.append(("PUT", op.key, op.value))
            elif op.op_type == "DELETE":
                staged[op.key] = None
                results[op.key] = None
                wal_payload.append(("DELETE", op.key, None))
            elif op.op_type == "CAS":
                cur = _get_cur(op.key)
                cur_ver = cur.version if cur else 0
                if op.expected_version is None or cur_ver != op.expected_version:
                    raise CasConflictError(f"CAS conflict on {op.key!r}")
                sv = StoredValue(op.value, cur_ver + 1, fencing_token)
                staged[op.key] = sv
                results[op.key] = sv
                wal_payload.append(("PUT", op.key, op.value))
            else:
                raise InvalidStorageOpError(f"unsupported op_type {op.op_type!r}")

        for k, sv in staged.items():
            if sv is None:
                self._data.pop((lock_key, k), None)
            else:
                self._data[(lock_key, k)] = sv

        self._high_watermark[lock_key] = fencing_token
        if self.wal is not None:
            self.wal.append(
                WALRecordType.STORAGE_COMMIT,
                lock_key,
                fencing_token,
                self.epoch,
                timestamp_ms,
                payload=tuple(wal_payload),
            )
        return results
