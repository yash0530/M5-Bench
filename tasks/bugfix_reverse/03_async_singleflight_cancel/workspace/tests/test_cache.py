import asyncio

import pytest

from coalesce import CoalescingCache


class FakeClock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class CountingLoader:
    def __init__(self, value="v", gate: asyncio.Event | None = None, exc: Exception | None = None):
        self.value, self.gate, self.exc = value, gate, exc
        self.calls = 0

    async def __call__(self):
        self.calls += 1
        if self.gate is not None:
            await self.gate.wait()
        if self.exc is not None:
            raise self.exc
        return f"{self.value}{self.calls}"


def run(coro):
    return asyncio.run(coro)


def test_miss_then_hit():
    async def main():
        cache = CoalescingCache(ttl=10, clock=FakeClock())
        loader = CountingLoader()
        assert await cache.get("k", loader) == "v1"
        assert await cache.get("k", loader) == "v1"
        assert loader.calls == 1
        assert cache.stats.hits == 1 and cache.stats.misses == 1

    run(main())


def test_ttl_expiry():
    async def main():
        clock = FakeClock()
        cache = CoalescingCache(ttl=10, clock=clock)
        loader = CountingLoader()
        await cache.get("k", loader)
        clock.t += 9.9
        assert await cache.get("k", loader) == "v1"
        clock.t += 0.1
        assert await cache.get("k", loader) == "v2"

    run(main())


def test_concurrent_callers_share_one_load():
    async def main():
        gate = asyncio.Event()
        cache = CoalescingCache(ttl=10, clock=FakeClock())
        loader = CountingLoader(gate=gate)
        tasks = [asyncio.create_task(cache.get("k", loader)) for _ in range(5)]
        await asyncio.sleep(0)
        assert cache.inflight() == 1
        gate.set()
        assert await asyncio.gather(*tasks) == ["v1"] * 5
        assert loader.calls == 1
        assert cache.stats.coalesced == 4
        assert cache.inflight() == 0

    run(main())


def test_errors_propagate_and_are_not_cached():
    async def main():
        cache = CoalescingCache(ttl=10, clock=FakeClock())
        bad = CountingLoader(exc=RuntimeError("upstream 503"))
        with pytest.raises(RuntimeError, match="503"):
            await cache.get("k", bad)
        good = CountingLoader()
        assert await cache.get("k", good) == "v1"
        assert cache.stats.errors == 1

    run(main())


def test_lru_bound():
    async def main():
        cache = CoalescingCache(ttl=10, clock=FakeClock(), max_entries=2)
        for k in "abc":
            await cache.get(k, CountingLoader(value=k))
        assert cache.peek("a") is None and cache.peek("c") == "c1"
        assert cache.stats.evictions == 1

    run(main())


def test_invalidate_drops_cached_value():
    async def main():
        cache = CoalescingCache(ttl=10, clock=FakeClock())
        loader = CountingLoader()
        await cache.get("k", loader)
        cache.invalidate("k")
        assert await cache.get("k", loader) == "v2"

    run(main())


@pytest.mark.parametrize("kwargs", [{"ttl": 0}, {"ttl": 1, "max_entries": 0}])
def test_validation(kwargs):
    with pytest.raises(ValueError):
        CoalescingCache(**kwargs)
