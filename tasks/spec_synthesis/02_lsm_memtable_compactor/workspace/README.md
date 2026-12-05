# lsmkv

Mini on-disk Log-Structured Merge-tree (LSM-tree) key-value storage engine
with WAL replay, memtable flushes to sorted SSTables, tombstone propagation,
leveled compaction, and crash recovery.

## Exceptions & Data Model

* `class CorruptionError(Exception)` — raised when an on-disk SSTable file
  (`.sst`) or manifest is corrupted (invalid magic, truncated payload, or
  checksum mismatch).
* `@dataclass(frozen=True) class StoreConfig`:
  * `memtable_max_bytes: int = 4096` — auto-flush threshold for active memtable
    payload bytes (`sum(len(k) + (0 if is_tombstone else len(v)))`).
  * `l0_compaction_trigger: int = 4` — compact all L0 SSTables into L1 when
    `len(L0) >= l0_compaction_trigger`.
  * `l1_max_bytes: int = 16384` — size budget in bytes for level 1; level `k >= 1`
    has budget `l1_max_bytes * (level_size_ratio ** (k - 1))`.
  * `level_size_ratio: int = 4` — multiplier between consecutive levels `>= 1`.
  * `target_sstable_bytes: int = 4096` — soft target size when splitting compacted
    output into non-overlapping SSTables at levels `>= 1`.
  * `sync_wal: bool = False` — if `True`, `os.fsync` WAL writes immediately.
* `@dataclass(frozen=True) class CompactionStats`:
  * `flushes: int` — cumulative memtable flushes performed.
  * `compactions: int` — cumulative compaction runs performed.
  * `level_counts: dict[int, int]` — number of active `.sst` files per level.
  * `level_bytes: dict[int, int]` — total bytes of active `.sst` files per level.
  * `memtable_entries: int` — number of entries (including tombstones) in memtable.
  * `memtable_bytes: int` — current accounted memtable bytes.

## Public API (`LSMStore`)

`class LSMStore`:

* `__init__(self, data_dir: str | Path, config: StoreConfig | None = None)`
  Opens or initializes an LSM store in `data_dir` (creating it if absent).
  Loads persisted SSTables and manifest, verifies SSTable integrity, cleans up
  orphan `.tmp` files, and replays any unflushed records from `data_dir / "wal.log"`.
  If the trailing record in `wal.log` is torn/incomplete or fails its CRC32
  checksum (simulating a crash mid-write), `wal.log` is safely truncated back to
  the end of the last valid record.
* `put(self, key: bytes, value: bytes) -> None`
  Requires `isinstance(key, bytes)` and `isinstance(value, bytes)` (else
  `TypeError`). Appends record to `wal.log`, updates memtable, and flushes to
  L0 if `memtable_bytes >= config.memtable_max_bytes`. Empty value `b""` is a
  valid live value distinct from deletion.
* `delete(self, key: bytes) -> None`
  Requires `isinstance(key, bytes)` (else `TypeError`). Appends a tombstone
  record to `wal.log`, records tombstone in memtable, and flushes to L0 if
  `memtable_bytes >= config.memtable_max_bytes`.
* `get(self, key: bytes) -> bytes | None`
  Returns the latest live `bytes` value for `key`, or `None` if `key` is absent
  or its newest record is a tombstone. Checks memtable -> L0 (newest to oldest)
  -> L1 -> L2 -> ...
* `scan(self, start: bytes | None = None, end: bytes | None = None) -> list[tuple[bytes, bytes]]`
  Returns all live `(key, value)` pairs sorted ascending by `key` with
  `start <= key` (when `start is not None`) and `key < end` (when `end is not None`).
  Tombstoned keys are excluded even if older versions exist in lower levels.
* `flush(self) -> None`
  If the memtable is non-empty, atomically writes its sorted entries to a new L0
  `.sst` file, updates the manifest atomically, resets `wal.log`, and runs
  automatic leveled compaction if triggered.
* `compact(self, full: bool = False) -> None`
  * When `full=False`: runs triggered leveled compaction (`L0 -> L1` when
    `len(L0) >= l0_compaction_trigger`, then `Lk -> L(k+1)` while level `k`
    bytes exceed its budget).
  * When `full=True`: compacts all levels down into a single deepest level
    (`>= 1`) with non-overlapping SSTables and drops all tombstones safely.
  * **Tombstone preservation**: during partial compaction into level `T`,
    tombstones MUST be preserved whenever any level `> T` is non-empty; they
    may only be dropped when no deeper level exists.
* `stats(self) -> CompactionStats`
  Returns current `CompactionStats`.
* `close(self) -> None` and `__enter__` / `__exit__`
  Closes open file descriptors cleanly **without** forcing a memtable flush
  (so `wal.log` remains intact for WAL replay on next open).

## On-Disk File Conventions

* WAL file: `data_dir / "wal.log"`
* SSTable files: `data_dir / "*.sst"` (immutable sorted files with CRC32
  integrity verification; corrupting an `.sst` file raises `CorruptionError`).
