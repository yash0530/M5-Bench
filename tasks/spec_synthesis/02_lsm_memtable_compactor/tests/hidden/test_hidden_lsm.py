"""Hidden tests for lsmkv: WAL replay, crash recovery, tombstones, compaction, and fuzzing."""

from __future__ import annotations

import random

import pytest

from lsmkv import CorruptionError, LSMStore, StoreConfig


def test_empty_value_vs_tombstone_and_scan_bounds(tmp_path):
    cfg = StoreConfig(memtable_max_bytes=512)
    with LSMStore(tmp_path, cfg) as s:
        s.put(b"a", b"")
        s.put(b"b", b"val_b")
        s.put(b"c", b"val_c")
        s.put(b"d", b"val_d")
        assert s.get(b"a") == b""
        assert s.get(b"missing") is None

        s.delete(b"c")
        assert s.get(b"c") is None
        assert s.scan() == [(b"a", b""), (b"b", b"val_b"), (b"d", b"val_d")]
        assert s.scan(b"b", b"d") == [(b"b", b"val_b")]
        assert s.scan(b"d", b"b") == []
        assert s.scan(b"b", b"b") == []


def test_wal_replay_without_flush_and_torn_tail(tmp_path):
    cfg = StoreConfig(memtable_max_bytes=10_000)
    with LSMStore(tmp_path, cfg) as s:
        for i in range(15):
            s.put(f"k{i:02d}".encode(), f"v{i:02d}".encode())
        s.delete(b"k05")
        s.put(b"k07", b"updated_07")
        assert s.stats().flushes == 0

    wal_path = tmp_path / "wal.log"
    assert wal_path.exists() and wal_path.stat().st_size > 0
    # Append corrupt/partial trailing bytes simulating a power-loss crash
    wal_path.write_bytes(wal_path.read_bytes() + b"\x01\x00\x00\x00\x00\x00\x00\x99corrupt_tail")

    with LSMStore(tmp_path, cfg) as s2:
        assert s2.get(b"k05") is None
        assert s2.get(b"k07") == b"updated_07"
        assert s2.get(b"k14") == b"v14"
        s2.put(b"k15", b"v15")
        s2.flush()

    with LSMStore(tmp_path, cfg) as s3:
        assert s3.get(b"k15") == b"v15"
        assert s3.get(b"k05") is None


def test_corrupted_sstable_raises_corruption_error(tmp_path):
    cfg = StoreConfig(memtable_max_bytes=64)
    with LSMStore(tmp_path, cfg) as s:
        for i in range(6):
            s.put(f"key_{i}".encode(), b"value_" + b"a" * 20)
        s.flush()

    ssts = sorted(tmp_path.glob("*.sst"))
    assert len(ssts) >= 1
    target = ssts[0]
    raw = bytearray(target.read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    target.write_bytes(bytes(raw))

    with pytest.raises(CorruptionError):
        with LSMStore(tmp_path, cfg) as broken:
            broken.get(b"key_0")


def test_tombstone_propagation_and_full_compaction(tmp_path):
    cfg = StoreConfig(
        memtable_max_bytes=128,
        l0_compaction_trigger=2,
        l1_max_bytes=220,
        level_size_ratio=2,
        target_sstable_bytes=128,
    )
    with LSMStore(tmp_path, cfg) as s:
        # Push target key deep into L2+
        s.put(b"target_key", b"alive_payload_" * 3)
        for i in range(30):
            s.put(f"fill_{i:03d}".encode(), b"p" * 40)
        s.flush()
        st = s.stats()
        assert any(lv >= 2 for lv in st.level_counts), f"expected L2+, got {st.level_counts}"

        # Overwrite and then delete target_key; flush & compact L0->L1
        s.put(b"target_key", b"temp")
        s.flush()
        s.delete(b"target_key")
        s.flush()
        # Trigger L0->L1 compaction while L2 still holds old target_key
        s.put(b"extra_a", b"1")
        s.flush()

        assert s.get(b"target_key") is None
        assert all(k != b"target_key" for k, _ in s.scan())

    # Reopen and verify no resurrection
    with LSMStore(tmp_path, cfg) as s2:
        assert s2.get(b"target_key") is None
        s2.compact(full=True)
        assert s2.get(b"target_key") is None
        assert all(k != b"target_key" for k, _ in s2.scan())
        # Full compaction leaves a single compacted level >= 1
        st2 = s2.stats()
        assert len(st2.level_counts) <= 1


def test_randomized_differential_against_dict_with_reopens(tmp_path):
    rng = random.Random(202602)
    cfg = StoreConfig(
        memtable_max_bytes=160,
        l0_compaction_trigger=3,
        l1_max_bytes=320,
        level_size_ratio=2,
        target_sstable_bytes=140,
    )
    ref: dict[bytes, bytes] = {}
    store = LSMStore(tmp_path, cfg)

    try:
        for step in range(260):
            op = rng.choices(["put", "delete", "scan", "flush", "reopen"], weights=[50, 20, 12, 10, 8])[0]
            key = f"k{rng.randint(0, 45):02d}".encode()

            if op == "put":
                val = rng.randbytes(rng.choice([0, 8, 35, 70]))
                store.put(key, val)
                ref[key] = val
            elif op == "delete":
                store.delete(key)
                ref.pop(key, None)
            elif op == "scan":
                a = f"k{rng.randint(0, 50):02d}".encode()
                b = f"k{rng.randint(0, 50):02d}".encode()
                expected = sorted((k, v) for k, v in ref.items() if a <= k < b)
                assert store.scan(a, b) == expected
            elif op == "flush":
                store.flush()
            elif op == "reopen":
                store.close()
                store = LSMStore(tmp_path, cfg)

            if step % 20 == 0:
                probe = f"k{rng.randint(0, 45):02d}".encode()
                assert store.get(probe) == ref.get(probe)

        assert store.scan() == sorted(ref.items())
        store.compact(full=True)
        assert store.scan() == sorted(ref.items())
    finally:
        store.close()
