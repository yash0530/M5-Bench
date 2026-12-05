#!/usr/bin/env bash
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

cat > src/safearchive/extractor.py <<'PYEOF'
"""Hardened ZIP and TAR archive extractor."""

from __future__ import annotations

import os
import stat
import tarfile
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import IO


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


_CHUNK_SIZE = 65536
_SPECIAL_ZIP_TYPES = frozenset(
    {stat.S_IFLNK, stat.S_IFCHR, stat.S_IFBLK, stat.S_IFIFO, stat.S_IFSOCK}
)


def _normalize_member_path(raw_name: str, is_dir: bool) -> str | None:
    if not isinstance(raw_name, str) or "\x00" in raw_name:
        raise PathTraversalError("null byte or invalid entry name")
    norm = raw_name.replace("\\", "/")
    if norm.startswith("/"):
        raise PathTraversalError(f"absolute path not allowed: {raw_name!r}")
    if len(norm) >= 2 and norm[1] == ":" and norm[0].isalpha():
        raise PathTraversalError(f"drive-prefixed path not allowed: {raw_name!r}")

    stripped = norm.rstrip("/")
    if stripped == "" or stripped == ".":
        if is_dir or norm in ("", ".", "./"):
            return None
        raise PathTraversalError(f"invalid entry path: {raw_name!r}")

    parts: list[str] = []
    for seg in stripped.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            raise PathTraversalError(f"path traversal not allowed: {raw_name!r}")
        parts.append(seg)

    if not parts:
        return None
    return "/".join(parts)


def _collision_key(rel_posix: str) -> str:
    return unicodedata.normalize("NFC", rel_posix).casefold()


def _register_entry(
    rel_posix: str,
    is_dir: bool,
    seen_files: dict[str, str],
    seen_dirs: set[str],
) -> None:
    parts = rel_posix.split("/")
    for i in range(1, len(parts)):
        anc = "/".join(parts[:i])
        anc_key = _collision_key(anc)
        if anc_key in seen_files:
            raise PathCollisionError(f"directory {anc!r} collides with file {seen_files[anc_key]!r}")
        seen_dirs.add(anc_key)

    key = _collision_key(rel_posix)
    if is_dir:
        if key in seen_files:
            raise PathCollisionError(f"directory {rel_posix!r} collides with file {seen_files[key]!r}")
        seen_dirs.add(key)
    else:
        if key in seen_files:
            raise PathCollisionError(f"duplicate normalized path {rel_posix!r} vs {seen_files[key]!r}")
        if key in seen_dirs:
            raise PathCollisionError(f"file {rel_posix!r} collides with directory")
        seen_files[key] = rel_posix


def _check_ratio(uncompressed: int, compressed: int, policy: ExtractionPolicy) -> None:
    if compressed <= 0 and uncompressed > 0:
        raise ZipBombError("zero compressed size with non-zero payload")
    if uncompressed > policy.min_ratio_check_bytes:
        ratio = uncompressed / max(compressed, 1)
        if ratio > policy.max_compression_ratio:
            raise ZipBombError(
                f"compression ratio {ratio:.1f} exceeds limit {policy.max_compression_ratio}"
            )


def _ensure_safe_dir(
    dest_root: Path,
    rel_posix: str,
    created_dirs: list[Path],
) -> Path:
    cur = dest_root
    for part in rel_posix.split("/"):
        cur = cur / part
        if cur.is_symlink():
            raise SymlinkEscapeError(f"pre-existing symlink in destination path: {cur}")
        if cur.exists():
            if not cur.is_dir():
                raise PathCollisionError(f"expected directory at {cur}, found file")
        else:
            cur.mkdir()
            created_dirs.append(cur)
        if not cur.resolve().is_relative_to(dest_root):
            raise PathTraversalError(f"resolved directory escaped destination: {cur}")
    return cur


def _open_safe_target(
    dest_root: Path,
    rel_posix: str,
    policy: ExtractionPolicy,
    created_dirs: list[Path],
    created_files: list[Path],
) -> int:
    parts = rel_posix.split("/")
    if len(parts) > 1:
        parent = _ensure_safe_dir(dest_root, "/".join(parts[:-1]), created_dirs)
    else:
        parent = dest_root

    target = parent / parts[-1]
    if target.is_symlink():
        raise SymlinkEscapeError(f"pre-existing symlink at target: {target}")
    if target.exists():
        if target.is_dir() or not policy.overwrite:
            raise PathCollisionError(f"target already exists: {target}")
    resolved_parent = parent.resolve()
    if not resolved_parent.is_relative_to(dest_root):
        raise PathTraversalError(f"target parent escaped destination: {target}")

    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    flags |= os.O_TRUNC if policy.overwrite else os.O_EXCL
    try:
        fd = os.open(target, flags, 0o644)
    except OSError as exc:
        if target.is_symlink():
            raise SymlinkEscapeError(f"refused to follow symlink at {target}") from exc
        if not policy.overwrite and target.exists():
            raise PathCollisionError(f"target already exists: {target}") from exc
        raise ArchiveSecurityError(f"failed to open target {target}: {exc}") from exc
    created_files.append(target)
    return fd


def _stream_copy(
    src_stream: IO[bytes],
    fd: int,
    *,
    policy: ExtractionPolicy,
    total_so_far: int,
    archive_bytes: int,
    entry_compress_size: int | None = None,
) -> int:
    written = 0
    try:
        while True:
            chunk = src_stream.read(_CHUNK_SIZE)
            if not chunk:
                break
            written += len(chunk)
            if written > policy.max_file_bytes:
                raise ZipBombError("entry exceeds max_file_bytes")
            if total_so_far + written > policy.max_total_bytes:
                raise ZipBombError("archive exceeds max_total_bytes")
            if entry_compress_size is not None:
                _check_ratio(written, entry_compress_size, policy)
            _check_ratio(total_so_far + written, archive_bytes, policy)
            os.write(fd, chunk)
    finally:
        os.close(fd)
    return written


def _rollback(created_files: list[Path], created_dirs: list[Path]) -> None:
    for f in reversed(created_files):
        try:
            f.unlink(missing_ok=True)
        except OSError:
            pass
    for d in reversed(created_dirs):
        try:
            d.rmdir()
        except OSError:
            pass


def _extract_zip(
    src: Path,
    dest_root: Path,
    policy: ExtractionPolicy,
    archive_bytes: int,
) -> list[Path]:
    with zipfile.ZipFile(src, "r") as zf:
        infos = zf.infolist()
        if len(infos) > policy.max_entries:
            raise ZipBombError(f"entry count {len(infos)} exceeds {policy.max_entries}")

        seen_files: dict[str, str] = {}
        seen_dirs: set[str] = set()
        plan: list[tuple[zipfile.ZipInfo, str, bool]] = []
        declared_total = 0

        for info in infos:
            mode_type = stat.S_IFMT(info.external_attr >> 16)
            if mode_type in _SPECIAL_ZIP_TYPES:
                raise SymlinkEscapeError(f"disallowed special/symlink ZIP entry: {info.filename!r}")
            is_dir = info.is_dir() or mode_type == stat.S_IFDIR
            rel = _normalize_member_path(info.filename, is_dir)
            if rel is None:
                continue
            _register_entry(rel, is_dir, seen_files, seen_dirs)
            if not is_dir:
                if info.file_size > policy.max_file_bytes:
                    raise ZipBombError(f"entry {rel!r} exceeds max_file_bytes")
                declared_total += info.file_size
                if declared_total > policy.max_total_bytes:
                    raise ZipBombError("declared archive size exceeds max_total_bytes")
                _check_ratio(info.file_size, info.compress_size, policy)
            plan.append((info, rel, is_dir))

        created_dirs: list[Path] = []
        created_files: list[Path] = []
        extracted: list[Path] = []
        total_written = 0

        try:
            for info, rel, is_dir in plan:
                if is_dir:
                    _ensure_safe_dir(dest_root, rel, created_dirs)
                    continue
                fd = _open_safe_target(dest_root, rel, policy, created_dirs, created_files)
                with zf.open(info, "r") as member_stream:
                    nbytes = _stream_copy(
                        member_stream,
                        fd,
                        policy=policy,
                        total_so_far=total_written,
                        archive_bytes=archive_bytes,
                        entry_compress_size=info.compress_size,
                    )
                if nbytes != info.file_size:
                    raise ZipBombError(f"entry {rel!r} size mismatch against header")
                total_written += nbytes
                extracted.append((dest_root / rel).resolve())
        except Exception:
            _rollback(created_files, created_dirs)
            raise
        return extracted


def _extract_tar(
    src: Path,
    dest_root: Path,
    policy: ExtractionPolicy,
    archive_bytes: int,
) -> list[Path]:
    try:
        tf_ctx = tarfile.open(src, "r:*")
    except tarfile.TarError as exc:
        raise ArchiveSecurityError(f"unsupported or corrupt archive: {exc}") from exc

    with tf_ctx as tf:
        try:
            members = tf.getmembers()
        except tarfile.TarError as exc:
            raise ArchiveSecurityError(f"corrupt tar stream: {exc}") from exc

        if len(members) > policy.max_entries:
            raise ZipBombError(f"entry count {len(members)} exceeds {policy.max_entries}")

        seen_files: dict[str, str] = {}
        seen_dirs: set[str] = set()
        plan: list[tuple[tarfile.TarInfo, str, bool]] = []
        declared_total = 0

        for m in members:
            if m.issym() or m.islnk() or not (m.isfile() or m.isdir()):
                raise SymlinkEscapeError(f"disallowed symlink, hardlink, or special TAR entry: {m.name!r}")
            rel = _normalize_member_path(m.name, m.isdir())
            if rel is None:
                continue
            _register_entry(rel, m.isdir(), seen_files, seen_dirs)
            if m.isfile():
                if m.size > policy.max_file_bytes:
                    raise ZipBombError(f"entry {rel!r} exceeds max_file_bytes")
                declared_total += m.size
                if declared_total > policy.max_total_bytes:
                    raise ZipBombError("declared archive size exceeds max_total_bytes")
                _check_ratio(declared_total, archive_bytes, policy)
            plan.append((m, rel, m.isdir()))

        created_dirs: list[Path] = []
        created_files: list[Path] = []
        extracted: list[Path] = []
        total_written = 0

        try:
            for m, rel, is_dir in plan:
                if is_dir:
                    _ensure_safe_dir(dest_root, rel, created_dirs)
                    continue
                fd = _open_safe_target(dest_root, rel, policy, created_dirs, created_files)
                member_stream = tf.extractfile(m)
                if member_stream is None:
                    os.close(fd)
                    raise ArchiveSecurityError(f"could not read tar member {rel!r}")
                with member_stream:
                    nbytes = _stream_copy(
                        member_stream,
                        fd,
                        policy=policy,
                        total_so_far=total_written,
                        archive_bytes=archive_bytes,
                    )
                total_written += nbytes
                extracted.append((dest_root / rel).resolve())
        except Exception:
            _rollback(created_files, created_dirs)
            raise
        return extracted


def safe_extract(
    archive_path: str | Path,
    dest_dir: str | Path,
    *,
    policy: ExtractionPolicy | None = None,
) -> list[Path]:
    """Safely extract a ZIP or TAR archive into dest_dir."""
    pol = policy or ExtractionPolicy()
    src = Path(archive_path)
    if not src.is_file():
        raise ArchiveSecurityError(f"archive does not exist: {src}")
    archive_bytes = src.stat().st_size

    dest_raw = Path(dest_dir)
    if dest_raw.is_symlink():
        raise SymlinkEscapeError(f"destination root cannot be a symlink: {dest_raw}")
    dest_raw.mkdir(parents=True, exist_ok=True)
    dest_root = dest_raw.resolve()

    if zipfile.is_zipfile(src):
        return _extract_zip(src, dest_root, pol, archive_bytes)
    return _extract_tar(src, dest_root, pol, archive_bytes)
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for safearchive security vulnerabilities."""

import io
import tarfile
import zipfile

import pytest

from safearchive import (
    ExtractionPolicy,
    PathCollisionError,
    PathTraversalError,
    SymlinkEscapeError,
    ZipBombError,
    safe_extract,
)


def test_blocks_zip_slip_absolute_and_symlink(tmp_path):
    zip_slip = tmp_path / "slip.zip"
    with zipfile.ZipFile(zip_slip, "w") as zf:
        zf.writestr("../escape.txt", b"bad")
    with pytest.raises(PathTraversalError):
        safe_extract(zip_slip, tmp_path / "d1")

    tar_sym = tmp_path / "sym.tar"
    with tarfile.open(tar_sym, "w") as tf:
        s = tarfile.TarInfo("link")
        s.type = tarfile.SYMTYPE
        s.linkname = "/etc"
        tf.addfile(s)
    with pytest.raises(SymlinkEscapeError):
        safe_extract(tar_sym, tmp_path / "d2")


def test_blocks_zip_bomb_and_case_collision(tmp_path):
    bomb = tmp_path / "bomb.zip"
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("big.bin", b"\x00" * 200_000)
    with pytest.raises(ZipBombError):
        safe_extract(bomb, tmp_path / "d3", policy=ExtractionPolicy(max_compression_ratio=20.0))

    coll = tmp_path / "coll.zip"
    with zipfile.ZipFile(coll, "w") as zf:
        zf.writestr("App.json", b"1")
        zf.writestr("app.json", b"2")
    with pytest.raises(PathCollisionError):
        safe_extract(coll, tmp_path / "d4")
PYEOF
