"""Archive extraction engine (vulnerable initial version)."""

from __future__ import annotations

import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path


class ArchiveSecurityError(ValueError):
    """Base error for unsafe archive contents."""


class PathTraversalError(ArchiveSecurityError):
    """Raised on directory traversal or absolute path entries."""


class SymlinkEscapeError(ArchiveSecurityError):
    """Raised on symlinks, hardlinks, or symlink-following writes."""


class ZipBombError(ArchiveSecurityError):
    """Raised when archive exceeds entry, size, or compression ratio limits."""


class PathCollisionError(ArchiveSecurityError):
    """Raised on normalized path collisions or disallowed overwrites."""


@dataclass(frozen=True)
class ExtractionPolicy:
    max_entries: int = 1000
    max_file_bytes: int = 10 * 1024 * 1024
    max_total_bytes: int = 50 * 1024 * 1024
    max_compression_ratio: float = 100.0
    min_ratio_check_bytes: int = 4096
    overwrite: bool = False


def safe_extract(
    archive_path: str | Path,
    dest_dir: str | Path,
    *,
    policy: ExtractionPolicy | None = None,
) -> list[Path]:
    """Extract a ZIP or TAR archive into dest_dir (vulnerable initial implementation)."""
    _ = policy or ExtractionPolicy()
    src = Path(archive_path)
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []

    if zipfile.is_zipfile(src):
        with zipfile.ZipFile(src, "r") as zf:
            # BUG: no path traversal, symlink, collision, or zip-bomb checks.
            for info in zf.infolist():
                if info.is_dir():
                    (dest / info.filename).mkdir(parents=True, exist_ok=True)
                    continue
                target = dest / info.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(info))
                extracted.append(target.resolve())
        return extracted

    try:
        with tarfile.open(src, "r:*") as tf:
            # BUG: extractall without filter, allowing traversal, symlinks, bombs, collisions.
            tf.extractall(dest)
            for m in tf.getmembers():
                if m.isfile():
                    extracted.append((dest / m.name).resolve())
        return extracted
    except tarfile.TarError as exc:
        raise ArchiveSecurityError(f"unsupported or corrupt archive: {exc}") from exc
