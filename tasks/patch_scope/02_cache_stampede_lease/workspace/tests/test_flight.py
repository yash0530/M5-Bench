import pytest

from cachekit import CacheStats, MemoryStore, SingleFlightCache


class FakeClock:
    def __init__(self, t: float = 10.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def test_hit_and_expiry():
    clk = FakeClock(100.0)
    stats = CacheStats()
    cache = SingleFlightCache(MemoryStore(), clock=clk, stats=stats)
    calls = 0

    def load():
        nonlocal calls
        calls += 1
        return f"v{calls}"

    assert cache.get_or_load("k", load, ttl=5.0) == "v1"
    assert cache.get_or_load("k", load, ttl=5.0) == "v1"
    clk.t = 105.0
    assert cache.get_or_load("k", load, ttl=5.0) == "v2"
    snap = stats.snapshot()
    assert snap["hits"] == 1
    assert snap["misses"] == 2
    assert snap["loads"] == 2


def test_invalidate_forces_reload():
    clk = FakeClock(0.0)
    cache = SingleFlightCache(MemoryStore(), clock=clk)
    n = 0

    def load():
        nonlocal n
        n += 1
        return n

    assert cache.get_or_load("x", load, ttl=10.0) == 1
    assert cache.invalidate("x") is True
    assert cache.invalidate("x") is False
    assert cache.get_or_load("x", load, ttl=10.0) == 2


def test_ttl_validation():
    cache = SingleFlightCache(MemoryStore())
    with pytest.raises(ValueError):
        cache.get_or_load("k", lambda: 1, ttl=0)
