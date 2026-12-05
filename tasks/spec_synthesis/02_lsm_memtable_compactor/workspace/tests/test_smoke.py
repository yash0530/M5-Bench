"""Public smoke tests for lsmkv."""

from lsmkv import LSMStore, StoreConfig


def test_smoke_put_get_delete_scan(tmp_path):
    with LSMStore(tmp_path, StoreConfig(memtable_max_bytes=1024)) as store:
        store.put(b"a", b"1")
        store.put(b"b", b"2")
        store.put(b"c", b"3")
        assert store.get(b"b") == b"2"
        store.delete(b"b")
        assert store.get(b"b") is None
        assert store.scan(b"a", b"d") == [(b"a", b"1"), (b"c", b"3")]


def test_smoke_flush_and_reopen(tmp_path):
    with LSMStore(tmp_path) as store:
        store.put(b"k1", b"v1")
        store.flush()
    with LSMStore(tmp_path) as reopened:
        assert reopened.get(b"k1") == b"v1"
