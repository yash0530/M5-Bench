# safearchive

Hardened Python 3.12 stdlib-only `.zip` and `.tar` / `.tar.gz` / `.tgz` archive
extractor.

## Exceptions

All security and validation rejections inherit from `ArchiveSecurityError(ValueError)`:

- `PathTraversalError(ArchiveSecurityError)`
- `SymlinkEscapeError(ArchiveSecurityError)`
- `ZipBombError(ArchiveSecurityError)`
- `PathCollisionError(ArchiveSecurityError)`

## Data Model

```python
@dataclass(frozen=True)
class ExtractionPolicy:
    max_entries: int = 1000
    max_file_bytes: int = 10 * 1024 * 1024
    max_total_bytes: int = 50 * 1024 * 1024
    max_compression_ratio: float = 100.0
    min_ratio_check_bytes: int = 4096
    overwrite: bool = False
```

## Public API

### `safe_extract(archive_path: str | Path, dest_dir: str | Path, *, policy: ExtractionPolicy | None = None) -> list[Path]`

Extracts regular files and directories from a ZIP or TAR archive into
`dest_dir` and returns the list of extracted regular file `Path` objects
(resolved paths inside `dest_dir`).

Required security guarantees:

1. **Path traversal & absolute path blocking (`PathTraversalError`)**:
   - Reject NUL bytes (`\x00`), Windows drive prefixes (e.g., `C:...`), and
     leading `/` or `\` paths.
   - Normalize `\` to `/` and collapse benign `.` / duplicate `/` segments. A
     standalone root `.` / `./` directory entry is ignored cleanly.
   - Reject any entry containing a `..` segment anywhere in the path.
   - Verify the resolved destination path stays strictly within
     `Path(dest_dir).resolve()`.
2. **Symlink, hardlink, and special-file blocking (`SymlinkEscapeError`)**:
   - Reject TAR symlinks (`issym`), TAR hardlinks (`islnk`), and TAR non-file /
     non-directory special entries (FIFOs, character/block devices).
   - Reject ZIP entries whose Unix mode (`external_attr >> 16`) is a symlink
     (`stat.S_IFLNK`) or special file (`S_IFCHR`, `S_IFBLK`, `S_IFIFO`,
     `S_IFSOCK`).
   - Before writing any directory or file inside `dest_dir`, verify no existing
     component along the relative path inside `dest_dir` is a symlink, and open
     target files with `O_NOFOLLOW` so pre-existing symlinks cannot be followed.
3. **Decompression bomb & resource limits (`ZipBombError`)**:
   - Enforce `len(entries) <= policy.max_entries`.
   - Never call `extractall()` or unbounded `.read()`. Stream members in chunks
     (e.g., 64 KiB) while counting actual decompressed bytes per file and in
     total.
   - Reject any entry whose declared or actual uncompressed size exceeds
     `policy.max_file_bytes`, or if cumulative bytes exceed
     `policy.max_total_bytes`.
   - Enforce `max_compression_ratio`:
     - For ZIP entries: reject if `compress_size == 0` and uncompressed size > 0,
       or if `actual_bytes > policy.min_ratio_check_bytes` and
       `actual_bytes / max(compress_size, 1) > policy.max_compression_ratio`
       (check both declared `file_size` and actual streamed bytes).
     - For compressed archives (`.tar.gz` / `.tgz` / `.tar.bz2` / `.tar.xz` /
       `.zip`): if cumulative extracted bytes exceed
       `policy.min_ratio_check_bytes` and
       `total_bytes / max(archive_file_bytes, 1) > policy.max_compression_ratio`,
       reject with `ZipBombError`.
4. **Normalized path collisions & overwrite protection (`PathCollisionError`)**:
   - Compute collision keys as `unicodedata.normalize("NFC", rel_posix).casefold()`.
   - Reject duplicate normalized file paths, file-vs-directory conflicts (e.g.,
     file `a` and file `a/b.txt`), and case-insensitive / NFC-vs-NFD collisions.
   - When `policy.overwrite` is `False`, reject extracting over an existing
     non-symlink file or directory conflict on disk (`PathCollisionError`).
5. **No partial extraction on failure**:
   - Pre-validate all archive headers before writing files, and roll back any
     files/directories newly created during `safe_extract` if a streaming error
     (such as a mid-stream `ZipBombError`) occurs.
