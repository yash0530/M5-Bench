# CacheKit Store Contract

`cachekit.store.MemoryStore` is shared with the external `batch-warmer` daemon.
Do not change `CacheEntry` fields, `MemoryStore` method signatures, or its
internal locking semantics. All coordination extensions (single-flight
coalescing, epoch fencing, stale fallback) belong in `cachekit.flight`.
