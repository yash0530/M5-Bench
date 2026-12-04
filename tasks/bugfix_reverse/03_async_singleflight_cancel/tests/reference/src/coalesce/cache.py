"""Request-coalescing TTL cache for asyncio services.

``CoalescingCache.get(key, loader)`` returns a cached value when fresh;
otherwise it runs ``loader()`` once and every concurrent caller asking for the
same key shares that single in-flight load ("single flight").

Contract (relied on by the gateway, see docs/ADR-007-coalescing.md):

* At most one load per key is in flight at a time; concurrent ``get`` calls
  for that key await the same load.
* A caller being cancelled (directly or by ``asyncio.wait_for`` timing out)
  only affects *that* caller: it receives ``CancelledError``; the shared load
  keeps running for the other waiters and, on success, its value is cached
  even if no caller is still waiting for it.
* If the load raises, every caller waiting on it gets that exception and
  nothing is cached; the next ``get`` starts a new load.
* ``invalidate(key)`` drops the cached value and *detaches* any in-flight load
  for the key: callers already awaiting it still receive its result, but that
  result is not cached, and the next ``get`` starts a fresh load.
* Successful values are fresh for ``ttl`` seconds measured with ``clock``
  from the moment the load completes.
"""
from __future__ import annotations

import asyncio
import functools
import time
from collections import OrderedDict
from typing import Awaitable, Callable, Generic, Hashable, TypeVar

from .stats import CacheStats

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")
Loader = Callable[[], Awaitable[V]]

_MISSING = object()


class CoalescingCache(Generic[K, V]):
    def __init__(self, *, ttl: float, clock: Callable[[], float] = time.monotonic, max_entries: int = 1024) -> None:
        if ttl <= 0:
            raise ValueError("ttl must be positive")
        if max_entries <= 0:
            raise ValueError("max_entries must be positive")
        self._ttl = ttl
        self._clock = clock
        self._max_entries = max_entries
        self._entries: OrderedDict[K, tuple[float, V]] = OrderedDict()
        self._inflight: dict[K, asyncio.Task] = {}
        self.stats = CacheStats()

    # ------------------------------------------------------------------ cache
    def _lookup(self, key: K):
        entry = self._entries.get(key)
        if entry is None:
            return _MISSING
        expires_at, value = entry
        if self._clock() >= expires_at:
            del self._entries[key]
            return _MISSING
        self._entries.move_to_end(key)
        return value

    def _store(self, key: K, value: V) -> None:
        self._entries[key] = (self._clock() + self._ttl, value)
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
            self.stats.evictions += 1

    def peek(self, key: K):
        """Return the fresh cached value or ``None`` without loading."""
        value = self._lookup(key)
        return None if value is _MISSING else value

    def invalidate(self, key: K) -> None:
        self._entries.pop(key, None)
        # Detach any in-flight load: current waiters still get its result, but
        # _finish() will not cache it and the next get() starts a fresh load.
        self._inflight.pop(key, None)

    def __len__(self) -> int:
        return len(self._entries)

    def inflight(self) -> int:
        return len(self._inflight)

    # ------------------------------------------------------------------- load
    async def get(self, key: K, loader: Loader) -> V:
        value = self._lookup(key)
        if value is not _MISSING:
            self.stats.hits += 1
            return value

        task = self._inflight.get(key)
        if task is not None:
            self.stats.coalesced += 1
        else:
            self.stats.misses += 1
            task = asyncio.ensure_future(self._load(loader))
            self._inflight[key] = task
            task.add_done_callback(functools.partial(self._finish, key))
        # shield(): cancelling this caller must not cancel the shared load.
        return await asyncio.shield(task)

    async def _load(self, loader: Loader) -> V:
        self.stats.loads += 1
        try:
            return await loader()
        except Exception:
            self.stats.errors += 1
            raise

    def _finish(self, key: K, task: asyncio.Task) -> None:
        # Always retrieve the outcome so an unobserved failure isn't logged as
        # "exception was never retrieved" when every caller was cancelled.
        failed = task.cancelled() or task.exception() is not None
        if self._inflight.get(key) is not task:
            return  # detached by invalidate(): never cache a stale result
        del self._inflight[key]
        if not failed:
            self._store(key, task.result())
