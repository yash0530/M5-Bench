from cachekit import CacheEntry, MemoryStore


def test_store_put_get_delete():
    store = MemoryStore()
    assert store.get_entry("a") is None
    entry = CacheEntry(value={"ok": True}, expires_at=100.0)
    store.put_entry("a", entry)
    assert store.get_entry("a") == entry
    assert store.keys() == ["a"]
    assert store.delete("a") is True
    assert store.delete("a") is False
    assert store.get_entry("a") is None
