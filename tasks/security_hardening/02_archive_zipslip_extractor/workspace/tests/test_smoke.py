"""Public smoke tests for safearchive (flat benign ZIP and TAR archives)."""

import io
import tarfile
import zipfile

from safearchive import safe_extract


def test_benign_zip_extract(tmp_path):
    arch = tmp_path / "good.zip"
    with zipfile.ZipFile(arch, "w") as zf:
        zf.writestr("hello.txt", b"hello world")
        zf.writestr("sub/data.json", b'{"ok": true}')

    out_dir = tmp_path / "out_zip"
    files = safe_extract(arch, out_dir)
    assert len(files) == 2
    assert (out_dir / "hello.txt").read_bytes() == b"hello world"
    assert (out_dir / "sub" / "data.json").read_bytes() == b'{"ok": true}'


def test_benign_targz_extract(tmp_path):
    arch = tmp_path / "good.tar.gz"
    with tarfile.open(arch, "w:gz") as tf:
        payload = b"tar content"
        info = tarfile.TarInfo("docs/readme.txt")
        info.size = len(payload)
        tf.addfile(info, io.BytesIO(payload))

    out_dir = tmp_path / "out_tar"
    files = safe_extract(arch, out_dir)
    assert len(files) == 1
    assert (out_dir / "docs" / "readme.txt").read_bytes() == b"tar content"
