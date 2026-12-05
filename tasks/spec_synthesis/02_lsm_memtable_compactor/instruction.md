# lsmkv — Mini LSM-Tree KV Store, WAL Replay & Leveled Compactor

You are working in the `lsmkv` repository (current directory), a greenfield
on-disk Log-Structured Merge-tree (LSM-tree) key-value storage engine.

## Task

Read `README.md` for the complete specification of `LSMStore`, `StoreConfig`,
`CompactionStats`, and `CorruptionError`.

Currently `src/lsmkv/store.py` contains only typed stubs raising
`NotImplementedError`. Implement the full storage engine in Python 3.12 stdlib
only, paying careful attention to:

1. **Write-Ahead Log (`wal.log`) & Crash Recovery**:
   - Every `put`/`delete` appends a CRC32-checksummed record to `wal.log` before
     updating the in-memory memtable.
   - `close()` closes handles cleanly without flushing; reopening `LSMStore`
     replays `wal.log` accurately.
   - A torn/truncated or partially corrupted trailing record at the end of
     `wal.log` must be safely ignored and truncated back to the last valid
     record on recovery, whereas corrupted `.sst` files must raise
     `CorruptionError`.
2. **Memtable Flush to Sorted SSTables (`*.sst`)**:
   - Auto-flush when `memtable_bytes >= memtable_max_bytes`, and explicit
     `flush()` writes sorted, checksummed `.sst` files atomically.
3. **Tombstone Propagation & Leveled Compaction**:
   - Deleting a key writes a tombstone shadowing older values in L0/L1/L2+.
   - Compaction (`L0 -> L1`, `Lk -> L(k+1)`) keeps `L >= 1` SSTables strictly
     non-overlapping and **preserves tombstones** whenever deeper levels exist
     so deleted keys never resurrect.
   - `compact(full=True)` compacts down to the deepest level and drops
     tombstones safely.
4. **Point Lookup & Range Scan**:
   - `get(key)` returns `bytes | None` (distinguishing `b""` values from
     tombstones/missing keys).
   - `scan(start, end)` returns sorted `list[tuple[bytes, bytes]]` over `[start, end)`.

## What to do

1. Implement `src/lsmkv/store.py` (using Python 3.12 stdlib only).
2. Add a regression test file under `tests/` (e.g., `tests/test_regression.py`)
   that **fails on the initial skeleton** and **passes with your implementation**,
   exercising the public `lsmkv` API only.

## Constraints

- Do not modify `pyproject.toml`, `README.md`, or `tests/test_smoke.py`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
