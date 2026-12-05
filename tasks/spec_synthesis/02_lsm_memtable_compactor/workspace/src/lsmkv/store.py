"""Stub interface for mini LSM-tree KV store."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


class CorruptionError(Exception):
    """Raised when an SSTable or manifest file fails integrity verification."""


@dataclass(frozen=True)
class StoreConfig:
    memtable_max_bytes: int = 4096
    l0_compaction_trigger: int = 4
    l1_max_bytes: int = 16384
    level_size_ratio: int = 4
    target_sstable_bytes: int = 4096
    sync_wal: bool = False


@dataclass(frozen=True)
class CompactionStats:
    flushes: int
    compactions: int
    level_counts: dict[int, int]
    level_bytes: dict[int, int]
    memtable_entries: int
    memtable_bytes: int


class LSMStore:
    """Persistent LSM-tree key-value store."""

    def __init__(self, data_dir: str | Path, config: StoreConfig | None = None) -> None:
        raise NotImplementedError("LSMStore.__init__ is not yet implemented")

    def put(self, key: bytes, value: bytes) -> None:
        raise NotImplementedError("LSMStore.put is not yet implemented")

    def delete(self, key: bytes) -> None:
        raise NotImplementedError("LSMStore.delete is not yet implemented")

    def get(self, key: bytes) -> bytes | None:
        raise NotImplementedError("LSMStore.get is not yet implemented")

    def scan(
        self,
        start: bytes | None = None,
        end: bytes | None = None,
    ) -> list[tuple[bytes, bytes]]:
        raise NotImplementedError("LSMStore.scan is not yet implemented")

    def flush(self) -> None:
        raise NotImplementedError("LSMStore.flush is not yet implemented")

    def compact(self, full: bool = False) -> None:
        raise NotImplementedError("LSMStore.compact is not yet implemented")

    def stats(self) -> CompactionStats:
        raise NotImplementedError("LSMStore.stats is not yet implemented")

    def close(self) -> None:
        raise NotImplementedError("LSMStore.close is not yet implemented")

    def __enter__(self) -> "LSMStore":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
