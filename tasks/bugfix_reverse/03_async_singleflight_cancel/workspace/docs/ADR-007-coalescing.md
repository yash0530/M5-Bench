# ADR-007: request coalescing in the gateway

## Context

The config service is slow (p99 ≈ 800 ms) and is hit by every gateway worker
for the same handful of tenant keys. Thundering herds after deploys took it
down twice.

## Decision

All tenant-config reads go through `coalesce.CoalescingCache`:

```python
config = await asyncio.wait_for(cache.get(tenant_id, lambda: fetch(tenant_id)), timeout=0.25)
```

* One upstream fetch per key at a time; concurrent readers share it.
* Readers have their own deadlines (`wait_for`). A reader timing out must not
  cancel the shared fetch or fail the other readers; the fetch completes in the
  background and warms the cache for the next wave.
* Errors are never cached.
* Admin writes call `cache.invalidate(tenant_id)`; a fetch that was already in
  flight may have read the old config, so its result must not be cached and new
  readers must trigger a new fetch.

## Consequences

Upstream load is bounded by (#keys × 1 / ttl) plus at most one extra fetch per
invalidation.
