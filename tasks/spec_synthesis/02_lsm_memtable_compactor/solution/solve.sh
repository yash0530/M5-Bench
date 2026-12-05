#!/usr/bin/env bash
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

cat > src/lsmkv/store.py <<'PYEOF'
"""Mini LSM-tree key-value store with WAL replay, leveled compaction, and crash recovery."""

from __future__ import annotations

import bisect
import json
import os
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

_SST_MAGIC = b"LSM1"
_SST_HDR = struct.Struct(">4sI")
_SST_REC = struct.Struct(">QBII")
_CRC_STRUCT = struct.Struct(">I")
_WAL_REC = struct.Struct(">BQII")

_OP_PUT = 1
_OP_DEL = 2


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


@dataclass(frozen=True)
class _SSTableMeta:
    sst_id: int
    filename: str
    min_key: bytes
    max_key: bytes
    size: int

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.sst_id,
            "filename": self.filename,
            "min_key_hex": self.min_key.hex(),
            "max_key_hex": self.max_key.hex(),
            "size": self.size,
        }

    @classmethod
    def from_dict(cls, d: dict[str, object]) -> "_SSTableMeta":
        try:
            return cls(
                sst_id=int(d["id"]),  # type: ignore[arg-type]
                filename=str(d["filename"]),
                min_key=bytes.fromhex(str(d["min_key_hex"])),
                max_key=bytes.fromhex(str(d["max_key_hex"])),
                size=int(d["size"]),  # type: ignore[arg-type]
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise CorruptionError(f"invalid SSTable metadata in manifest: {exc}") from exc


def _atomic_write_bytes(path: Path, data: bytes, sync: bool = False) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        if sync:
            os.fsync(fh.fileno())
    os.replace(tmp, path)


def _encode_sstable(entries: list[tuple[bytes, int, bool, bytes]]) -> bytes:
    parts: list[bytes] = [_SST_HDR.pack(_SST_MAGIC, len(entries))]
    for key, seq, is_tomb, val in entries:
        parts.append(_SST_REC.pack(seq, 1 if is_tomb else 0, len(key), len(val)))
        parts.append(key)
        if val:
            parts.append(val)
    body = b"".join(parts)
    crc = zlib.crc32(body) & 0xFFFFFFFF
    return body + _CRC_STRUCT.pack(crc)


def _read_sstable(path: Path) -> list[tuple[bytes, int, bool, bytes]]:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise CorruptionError(f"missing or unreadable SSTable {path.name}: {exc}") from exc
    if len(data) < _SST_HDR.size + _CRC_STRUCT.size:
        raise CorruptionError(f"SSTable {path.name} truncated")
    body = data[: -_CRC_STRUCT.size]
    (stored_crc,) = _CRC_STRUCT.unpack_from(data, len(body))
    if (zlib.crc32(body) & 0xFFFFFFFF) != stored_crc:
        raise CorruptionError(f"SSTable {path.name} CRC32 mismatch")
    magic, count = _SST_HDR.unpack_from(body, 0)
    if magic != _SST_MAGIC:
        raise CorruptionError(f"SSTable {path.name} invalid magic {magic!r}")
    pos = _SST_HDR.size
    out: list[tuple[bytes, int, bool, bytes]] = []
    for _ in range(count):
        if pos + _SST_REC.size > len(body):
            raise CorruptionError(f"SSTable {path.name} truncated record header")
        seq, tomb_flag, klen, vlen = _SST_REC.unpack_from(body, pos)
        pos += _SST_REC.size
        if pos + klen + vlen > len(body):
            raise CorruptionError(f"SSTable {path.name} truncated record payload")
        key = body[pos : pos + klen]
        pos += klen
        val = body[pos : pos + vlen]
        pos += vlen
        out.append((key, seq, bool(tomb_flag), val))
    if pos != len(body):
        raise CorruptionError(f"SSTable {path.name} trailing bytes")
    return out


class LSMStore:
    """Persistent LSM-tree key-value store."""

    def __init__(self, data_dir: str | Path, config: StoreConfig | None = None) -> None:
        self._dir = Path(data_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._config = config or StoreConfig()
        self._closed = False

        for tmp_file in self._dir.glob("*.tmp"):
            tmp_file.unlink(missing_ok=True)

        self._manifest_path = self._dir / "MANIFEST.json"
        self._wal_path = self._dir / "wal.log"

        self._next_sst_id = 1
        self._flushed_seq = 0
        self._flushes = 0
        self._compactions = 0
        self._levels: dict[int, list[_SSTableMeta]] = {}

        if self._manifest_path.exists():
            self._load_manifest()
            self._verify_all_sstables()
            self._cleanup_orphan_sstables()
        else:
            self._save_manifest()

        self._memtable: dict[bytes, tuple[int, bool, bytes]] = {}
        self._memtable_bytes = 0
        self._next_seq = self._flushed_seq + 1

        self._replay_wal()
        self._wal_fh = open(self._wal_path, "ab")

    def _load_manifest(self) -> None:
        try:
            raw = json.loads(self._manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CorruptionError(f"corrupt manifest: {exc}") from exc
        if not isinstance(raw, dict):
            raise CorruptionError("manifest root must be an object")
        try:
            self._next_sst_id = int(raw["next_sst_id"])
            self._flushed_seq = int(raw["flushed_seq"])
            self._flushes = int(raw.get("flushes", 0))
            self._compactions = int(raw.get("compactions", 0))
            levels_raw = raw["levels"]
            if not isinstance(levels_raw, dict):
                raise ValueError("levels must be dict")
            self._levels = {}
            for k_str, lst in levels_raw.items():
                lv = int(k_str)
                self._levels[lv] = [_SSTableMeta.from_dict(item) for item in lst]
        except (KeyError, TypeError, ValueError) as exc:
            raise CorruptionError(f"corrupt manifest fields: {exc}") from exc

    def _save_manifest(self) -> None:
        payload = {
            "version": 1,
            "next_sst_id": self._next_sst_id,
            "flushed_seq": self._flushed_seq,
            "flushes": self._flushes,
            "compactions": self._compactions,
            "levels": {
                str(lv): [m.to_dict() for m in lst]
                for lv, lst in sorted(self._levels.items())
                if lst
            },
        }
        data = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
        _atomic_write_bytes(self._manifest_path, data, sync=self._config.sync_wal)

    def _verify_all_sstables(self) -> None:
        for lst in self._levels.values():
            for meta in lst:
                _read_sstable(self._dir / meta.filename)

    def _cleanup_orphan_sstables(self) -> None:
        referenced = {m.filename for lst in self._levels.values() for m in lst}
        for p in self._dir.glob("*.sst"):
            if p.name not in referenced:
                p.unlink(missing_ok=True)

    def _replay_wal(self) -> None:
        if not self._wal_path.exists():
            return
        data = self._wal_path.read_bytes()
        pos = 0
        valid_end = 0
        max_seen_seq = self._flushed_seq
        while pos + _WAL_REC.size <= len(data):
            op, seq, klen, vlen = _WAL_REC.unpack_from(data, pos)
            if op not in (_OP_PUT, _OP_DEL) or (op == _OP_DEL and vlen != 0):
                break
            rec_end = pos + _WAL_REC.size + klen + vlen + _CRC_STRUCT.size
            if rec_end > len(data):
                break
            body = data[pos : rec_end - _CRC_STRUCT.size]
            (stored_crc,) = _CRC_STRUCT.unpack_from(data, rec_end - _CRC_STRUCT.size)
            if (zlib.crc32(body) & 0xFFFFFFFF) != stored_crc:
                break
            key_start = pos + _WAL_REC.size
            key = data[key_start : key_start + klen]
            val = data[key_start + klen : key_start + klen + vlen]
            if seq > self._flushed_seq:
                self._apply_memtable(key, seq, op == _OP_DEL, val)
            if seq > max_seen_seq:
                max_seen_seq = seq
            pos = rec_end
            valid_end = rec_end
        if valid_end != len(data):
            with open(self._wal_path, "r+b") as fh:
                fh.truncate(valid_end)
        self._next_seq = max(self._next_seq, max_seen_seq + 1)

    def _ensure_open(self) -> None:
        if self._closed:
            raise ValueError("LSMStore is closed")

    def _entry_size(self, key: bytes, is_tomb: bool, val: bytes) -> int:
        return len(key) + (0 if is_tomb else len(val))

    def _apply_memtable(self, key: bytes, seq: int, is_tomb: bool, val: bytes) -> None:
        old = self._memtable.get(key)
        if old is not None:
            self._memtable_bytes -= self._entry_size(key, old[1], old[2])
        self._memtable[key] = (seq, is_tomb, val)
        self._memtable_bytes += self._entry_size(key, is_tomb, val)

    def _append_wal(self, op: int, seq: int, key: bytes, val: bytes) -> None:
        body = _WAL_REC.pack(op, seq, len(key), len(val)) + key + val
        crc = zlib.crc32(body) & 0xFFFFFFFF
        self._wal_fh.write(body + _CRC_STRUCT.pack(crc))
        self._wal_fh.flush()
        if self._config.sync_wal:
            os.fsync(self._wal_fh.fileno())

    def put(self, key: bytes, value: bytes) -> None:
        self._ensure_open()
        if not isinstance(key, bytes) or not isinstance(value, bytes):
            raise TypeError("key and value must be bytes")
        seq = self._next_seq
        self._next_seq += 1
        self._append_wal(_OP_PUT, seq, key, value)
        self._apply_memtable(key, seq, False, value)
        if self._memtable_bytes >= self._config.memtable_max_bytes:
            self.flush()

    def delete(self, key: bytes) -> None:
        self._ensure_open()
        if not isinstance(key, bytes):
            raise TypeError("key must be bytes")
        seq = self._next_seq
        self._next_seq += 1
        self._append_wal(_OP_DEL, seq, key, b"")
        self._apply_memtable(key, seq, True, b"")
        if self._memtable_bytes >= self._config.memtable_max_bytes:
            self.flush()

    def _lookup_sstable(self, meta: _SSTableMeta, key: bytes) -> tuple[bool, bool, bytes]:
        if key < meta.min_key or key > meta.max_key:
            return False, False, b""
        entries = _read_sstable(self._dir / meta.filename)
        keys = [e[0] for e in entries]
        idx = bisect.bisect_left(keys, key)
        if idx < len(entries) and entries[idx][0] == key:
            _, _, is_tomb, val = entries[idx]
            return True, is_tomb, val
        return False, False, b""

    def get(self, key: bytes) -> bytes | None:
        self._ensure_open()
        if not isinstance(key, bytes):
            raise TypeError("key must be bytes")
        mem = self._memtable.get(key)
        if mem is not None:
            _, is_tomb, val = mem
            return None if is_tomb else val

        for meta in reversed(self._levels.get(0, [])):
            found, is_tomb, val = self._lookup_sstable(meta, key)
            if found:
                return None if is_tomb else val

        for lv in sorted(k for k in self._levels if k >= 1):
            for meta in self._levels[lv]:
                if key < meta.min_key:
                    break
                if key <= meta.max_key:
                    found, is_tomb, val = self._lookup_sstable(meta, key)
                    if found:
                        return None if is_tomb else val
                    break
        return None

    def scan(
        self,
        start: bytes | None = None,
        end: bytes | None = None,
    ) -> list[tuple[bytes, bytes]]:
        self._ensure_open()
        if start is not None and not isinstance(start, bytes):
            raise TypeError("start must be bytes or None")
        if end is not None and not isinstance(end, bytes):
            raise TypeError("end must be bytes or None")
        if start is not None and end is not None and start >= end:
            return []

        best: dict[bytes, tuple[int, bool, bytes]] = {}

        def _consider(k: bytes, seq: int, is_tomb: bool, val: bytes) -> None:
            if start is not None and k < start:
                return
            if end is not None and k >= end:
                return
            prev = best.get(k)
            if prev is None or seq > prev[0]:
                best[k] = (seq, is_tomb, val)

        for k, (seq, is_tomb, val) in self._memtable.items():
            _consider(k, seq, is_tomb, val)

        for lv in sorted(self._levels):
            for meta in self._levels[lv]:
                if end is not None and meta.min_key >= end:
                    continue
                if start is not None and meta.max_key < start:
                    continue
                for k, seq, is_tomb, val in _read_sstable(self._dir / meta.filename):
                    _consider(k, seq, is_tomb, val)

        return [
            (k, val)
            for k, (_, is_tomb, val) in sorted(best.items(), key=lambda item: item[0])
            if not is_tomb
        ]

    def _write_new_sstable(self, entries: list[tuple[bytes, int, bool, bytes]]) -> _SSTableMeta:
        sst_id = self._next_sst_id
        self._next_sst_id += 1
        filename = f"sst_{sst_id:06d}.sst"
        raw = _encode_sstable(entries)
        _atomic_write_bytes(self._dir / filename, raw, sync=self._config.sync_wal)
        return _SSTableMeta(
            sst_id=sst_id,
            filename=filename,
            min_key=entries[0][0],
            max_key=entries[-1][0],
            size=len(raw),
        )

    def _split_and_write(self, entries: list[tuple[bytes, int, bool, bytes]]) -> list[_SSTableMeta]:
        if not entries:
            return []
        target = max(1, self._config.target_sstable_bytes)
        out: list[_SSTableMeta] = []
        chunk: list[tuple[bytes, int, bool, bytes]] = []
        chunk_bytes = 0
        for e in entries:
            esize = len(e[0]) + len(e[3]) + _SST_REC.size
            if chunk and chunk_bytes + esize > target:
                out.append(self._write_new_sstable(chunk))
                chunk = []
                chunk_bytes = 0
            chunk.append(e)
            chunk_bytes += esize
        if chunk:
            out.append(self._write_new_sstable(chunk))
        return out

    def _merge_tables(
        self,
        tables: list[_SSTableMeta],
        *,
        drop_tombstones: bool,
    ) -> list[tuple[bytes, int, bool, bytes]]:
        merged: dict[bytes, tuple[int, bool, bytes]] = {}
        for meta in tables:
            for key, seq, is_tomb, val in _read_sstable(self._dir / meta.filename):
                prev = merged.get(key)
                if prev is None or seq > prev[0]:
                    merged[key] = (seq, is_tomb, val)
        return [
            (k, seq, is_tomb, val)
            for k, (seq, is_tomb, val) in sorted(merged.items(), key=lambda x: x[0])
            if not (drop_tombstones and is_tomb)
        ]

    def _overlaps(self, meta: _SSTableMeta, lo: bytes, hi: bytes) -> bool:
        return not (meta.max_key < lo or meta.min_key > hi)

    def _delete_tables(self, tables: list[_SSTableMeta]) -> None:
        for m in tables:
            (self._dir / m.filename).unlink(missing_ok=True)

    def flush(self) -> None:
        self._ensure_open()
        if not self._memtable:
            return
        entries = sorted(
            ((k, seq, is_tomb, val) for k, (seq, is_tomb, val) in self._memtable.items()),
            key=lambda e: e[0],
        )
        max_seq = max(e[1] for e in entries)
        meta = self._write_new_sstable(entries)
        self._levels.setdefault(0, []).append(meta)
        self._flushed_seq = max(self._flushed_seq, max_seq)
        self._flushes += 1
        self._save_manifest()

        self._wal_fh.close()
        with open(self._wal_path, "wb") as fh:
            if self._config.sync_wal:
                os.fsync(fh.fileno())
        self._wal_fh = open(self._wal_path, "ab")

        self._memtable.clear()
        self._memtable_bytes = 0
        self.compact(full=False)

    def _has_deeper_levels(self, target_level: int) -> bool:
        return any(lst for lv, lst in self._levels.items() if lv > target_level)

    def compact(self, full: bool = False) -> None:
        self._ensure_open()
        if full:
            all_tables = [m for lv in sorted(self._levels) for m in self._levels[lv]]
            if not all_tables:
                return
            target_lv = max([1] + [lv for lv, lst in self._levels.items() if lst])
            merged = self._merge_tables(all_tables, drop_tombstones=True)
            new_tables = self._split_and_write(merged)
            self._levels = {target_lv: new_tables} if new_tables else {}
            self._compactions += 1
            self._save_manifest()
            self._delete_tables(all_tables)
            return

        l0 = self._levels.get(0, [])
        if len(l0) >= self._config.l0_compaction_trigger:
            lo = min(m.min_key for m in l0)
            hi = max(m.max_key for m in l0)
            l1 = self._levels.get(1, [])
            overlap_l1 = [m for m in l1 if self._overlaps(m, lo, hi)]
            keep_l1 = [m for m in l1 if not self._overlaps(m, lo, hi)]
            inputs = l0 + overlap_l1
            drop_tombs = not self._has_deeper_levels(1)
            merged = self._merge_tables(inputs, drop_tombstones=drop_tombs)
            new_l1 = self._split_and_write(merged)
            self._levels[0] = []
            self._levels[1] = sorted(keep_l1 + new_l1, key=lambda m: m.min_key)
            self._compactions += 1
            self._save_manifest()
            self._delete_tables(inputs)

        lv = 1
        while lv in self._levels:
            cur = self._levels.get(lv, [])
            budget = self._config.l1_max_bytes * (self._config.level_size_ratio ** (lv - 1))
            while sum(m.size for m in cur) > budget and cur:
                picked = cur[0]
                nxt_list = self._levels.get(lv + 1, [])
                overlap_nxt = [m for m in nxt_list if self._overlaps(m, picked.min_key, picked.max_key)]
                keep_nxt = [m for m in nxt_list if not self._overlaps(m, picked.min_key, picked.max_key)]
                inputs = [picked] + overlap_nxt
                drop_tombs = not self._has_deeper_levels(lv + 1)
                merged = self._merge_tables(inputs, drop_tombstones=drop_tombs)
                new_nxt = self._split_and_write(merged)
                cur = cur[1:]
                self._levels[lv] = cur
                self._levels[lv + 1] = sorted(keep_nxt + new_nxt, key=lambda m: m.min_key)
                self._compactions += 1
                self._save_manifest()
                self._delete_tables(inputs)
            lv += 1

    def stats(self) -> CompactionStats:
        self._ensure_open()
        counts = {lv: len(lst) for lv, lst in sorted(self._levels.items()) if lst}
        nbytes = {lv: sum(m.size for m in lst) for lv, lst in sorted(self._levels.items()) if lst}
        return CompactionStats(
            flushes=self._flushes,
            compactions=self._compactions,
            level_counts=counts,
            level_bytes=nbytes,
            memtable_entries=len(self._memtable),
            memtable_bytes=self._memtable_bytes,
        )

    def close(self) -> None:
        if not self._closed:
            self._wal_fh.close()
            self._closed = True

    def __enter__(self) -> "LSMStore":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for WAL crash recovery, tombstone propagation, and leveled compaction."""

from lsmkv import LSMStore, StoreConfig


def test_wal_replay_and_torn_tail_recovery(tmp_path):
    cfg = StoreConfig(memtable_max_bytes=4096)
    with LSMStore(tmp_path, cfg) as s:
        s.put(b"alpha", b"one")
        s.put(b"beta", b"two")
        s.delete(b"alpha")

    # Simulate partial crash write at end of wal.log
    wal = tmp_path / "wal.log"
    wal.write_bytes(wal.read_bytes() + b"\x01\x00\x00\x00truncated_garbage")

    with LSMStore(tmp_path, cfg) as recovered:
        assert recovered.get(b"alpha") is None
        assert recovered.get(b"beta") == b"two"
        recovered.put(b"gamma", b"three")
        assert recovered.scan() == [(b"beta", b"two"), (b"gamma", b"three")]


def test_tombstone_prevents_zombie_resurrection(tmp_path):
    cfg = StoreConfig(
        memtable_max_bytes=120,
        l0_compaction_trigger=2,
        l1_max_bytes=200,
        level_size_ratio=2,
        target_sstable_bytes=120,
    )
    with LSMStore(tmp_path, cfg) as s:
        s.put(b"victim", b"original_value_" * 4)
        for i in range(20):
            s.put(f"pad_{i:03d}".encode(), b"x" * 40)
        s.flush()
        # Now delete victim and trigger L0->L1 compaction without touching deeper L2
        s.delete(b"victim")
        s.flush()
        s.put(b"trigger_l0", b"y" * 20)
        s.flush()
        assert s.get(b"victim") is None

    with LSMStore(tmp_path, cfg) as s2:
        assert s2.get(b"victim") is None
        assert all(k != b"victim" for k, _ in s2.scan())
PYEOF
