"""Hidden AppSec verification suite for safearchive."""

import io
import stat
import tarfile
import unicodedata
import zipfile
from pathlib import Path

import pytest

from safearchive import (
    ExtractionPolicy,
    PathCollisionError,
    PathTraversalError,
    SymlinkEscapeError,
    ZipBombError,
    safe_extract,
)


def test_zip_slip_and_absolute_paths_blocked(tmp_path: Path):
    outside = tmp_path / "pwned.txt"
    for bad_name in (
        "../pwned.txt",
        "sub/../../pwned.txt",
        "..\\pwned.txt",
        "a\\..\\..\\pwned.txt",
        "/tmp/pwned.txt",
        "//server/share/pwned.txt",
        "C:\\pwned.txt",
        "D:pwned.txt",
    ):
        arch = tmp_path / "slip.zip"
        with zipfile.ZipFile(arch, "w") as zf:
            zf.writestr(bad_name, b"evil")
        dest = tmp_path / "dest"
        with pytest.raises(PathTraversalError):
            safe_extract(arch, dest)
        assert not outside.exists()


def test_tar_traversal_and_absolute_blocked(tmp_path: Path):
    outside = tmp_path / "tar_pwned.txt"
    for bad_name in ("../tar_pwned.txt", "a/../../tar_pwned.txt", "/etc/passwd"):
        arch = tmp_path / "slip.tar"
        with tarfile.open(arch, "w") as tf:
            data = b"evil"
            ti = tarfile.TarInfo(bad_name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        dest = tmp_path / "dest_tar"
        with pytest.raises(PathTraversalError):
            safe_extract(arch, dest)
        assert not outside.exists()


def test_symlinks_hardlinks_and_preexisting_symlinks_blocked(tmp_path: Path):
    tar_sym = tmp_path / "sym.tar"
    secret_target = tmp_path / "secret.txt"
    secret_target.write_text("original", encoding="utf-8")
    with tarfile.open(tar_sym, "w") as tf:
        s = tarfile.TarInfo("escape")
        s.type = tarfile.SYMTYPE
        s.linkname = str(tmp_path)
        tf.addfile(s)
        f = tarfile.TarInfo("escape/secret.txt")
        f.size = 4
        tf.addfile(f, io.BytesIO(b"PWN!"))
    with pytest.raises(SymlinkEscapeError):
        safe_extract(tar_sym, tmp_path / "out_sym")
    assert secret_target.read_text(encoding="utf-8") == "original"

    tar_hl = tmp_path / "hard.tar"
    with tarfile.open(tar_hl, "w") as tf:
        h = tarfile.TarInfo("hl.txt")
        h.type = tarfile.LNKTYPE
        h.linkname = str(secret_target)
        tf.addfile(h)
    with pytest.raises(SymlinkEscapeError):
        safe_extract(tar_hl, tmp_path / "out_hl")

    zip_sym = tmp_path / "sym.zip"
    with zipfile.ZipFile(zip_sym, "w") as zf:
        zi = zipfile.ZipInfo("link_to_etc")
        zi.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(zi, b"/etc/passwd")
    with pytest.raises(SymlinkEscapeError):
        safe_extract(zip_sym, tmp_path / "out_zsym")

    dest_pre = tmp_path / "pre"
    dest_pre.mkdir()
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (dest_pre / "sub").symlink_to(outside_dir)
    clean_zip = tmp_path / "clean.zip"
    with zipfile.ZipFile(clean_zip, "w") as zf:
        zf.writestr("sub/drop.txt", b"hijacked")
    with pytest.raises(SymlinkEscapeError):
        safe_extract(clean_zip, dest_pre)
    assert not (outside_dir / "drop.txt").exists()


def test_zip_bomb_and_targz_bomb_and_rollback(tmp_path: Path):
    bomb_zip = tmp_path / "bomb.zip"
    with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("first_ok.txt", b"small")
        zf.writestr("zeros.bin", b"\x00" * (1024 * 1024))
    dest_b = tmp_path / "out_bomb"
    with pytest.raises(ZipBombError):
        safe_extract(
            bomb_zip,
            dest_b,
            policy=ExtractionPolicy(max_compression_ratio=50.0, min_ratio_check_bytes=4096),
        )
    assert not (dest_b / "first_ok.txt").exists()

    bomb_tgz = tmp_path / "bomb.tar.gz"
    with tarfile.open(bomb_tgz, "w:gz") as tf:
        for i in range(4):
            payload = b"A" * 100_000
            ti = tarfile.TarInfo(f"chunk_{i}.bin")
            ti.size = len(payload)
            tf.addfile(ti, io.BytesIO(payload))
    with pytest.raises(ZipBombError):
        safe_extract(
            bomb_tgz,
            tmp_path / "out_tgz_bomb",
            policy=ExtractionPolicy(max_file_bytes=200_000, max_total_bytes=250_000),
        )

    many_zip = tmp_path / "many.zip"
    with zipfile.ZipFile(many_zip, "w") as zf:
        for i in range(10):
            zf.writestr(f"f{i}.txt", b"x")
    with pytest.raises(ZipBombError):
        safe_extract(many_zip, tmp_path / "out_many", policy=ExtractionPolicy(max_entries=5))


def test_normalized_path_collisions_and_overwrite_protection(tmp_path: Path):
    case_zip = tmp_path / "case.zip"
    with zipfile.ZipFile(case_zip, "w") as zf:
        zf.writestr("Config.json", b'{"role":"user"}')
        zf.writestr("config.json", b'{"role":"admin"}')
    with pytest.raises(PathCollisionError):
        safe_extract(case_zip, tmp_path / "out_case")

    nfc = unicodedata.normalize("NFC", "café.txt")
    nfd = unicodedata.normalize("NFD", "café.txt")
    uni_zip = tmp_path / "uni.zip"
    with zipfile.ZipFile(uni_zip, "w") as zf:
        zf.writestr(nfc, b"one")
        zf.writestr(nfd, b"two")
    with pytest.raises(PathCollisionError):
        safe_extract(uni_zip, tmp_path / "out_uni")

    fd_zip = tmp_path / "fd.zip"
    with zipfile.ZipFile(fd_zip, "w") as zf:
        zf.writestr("item", b"file")
        zf.writestr("item/nested.txt", b"nested")
    with pytest.raises(PathCollisionError):
        safe_extract(fd_zip, tmp_path / "out_fd")

    good_zip = tmp_path / "good.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("./sub//a.txt", b"new")
    dest_ow = tmp_path / "out_ow"
    (dest_ow / "sub").mkdir(parents=True)
    (dest_ow / "sub" / "a.txt").write_bytes(b"existing")
    with pytest.raises(PathCollisionError):
        safe_extract(good_zip, dest_ow, policy=ExtractionPolicy(overwrite=False))
    assert (dest_ow / "sub" / "a.txt").read_bytes() == b"existing"

    safe_extract(good_zip, dest_ow, policy=ExtractionPolicy(overwrite=True))
    assert (dest_ow / "sub" / "a.txt").read_bytes() == b"new"
