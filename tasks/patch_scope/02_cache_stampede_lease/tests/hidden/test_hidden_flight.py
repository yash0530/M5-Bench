"""Hidden contract tests for CK-412 (never shipped to the agent)."""
from __future__ import annotations

import inspect
import threading
import time

import pytest

from cachekit import CacheEntry, CacheStats, MemoryStore, SingleFlightCache


class ManualClock:
    def __init__(self, t: float = 100.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def test_signature_and_stats_contract():
    params = inspect.signature(SingleFlightCache.get_or_load).parameters
    assert list(params) == ["self", "key", "loader", "ttl", "stale_ttl"]
    assert params["ttl"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["stale_ttl"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["stale_ttl"].default == 0.0

    stats = CacheStats()
    assert stats.snapshot() == {
        "hits": 0,
        "misses": 0,
        "loads": 0,
        "coalesced": 0,
        "stale_fallbacks": 0,
        "loader_errors": 0,
        "fenced_writes": 0,
    }


@pytest.mark.parametrize("bad_ttl", [0, -1, -0.01, True, False, float("nan"), float("inf")])
def test_invalid_ttl_does_not_touch_store_or_loader(bad_ttl):
    store = MemoryStore()
    store.put_entry("k", CacheEntry("cached", 9999.0))
    cache = SingleFlightCache(store, clock=ManualClock(10.0))
    called = False

    def loader():
        nonlocal called
        called = True
        return "new"

    with pytest.raises(ValueError):
        cache.get_or_load("k", loader, ttl=bad_ttl)
    assert called is False
    assert cache.stats.snapshot()["hits"] == 0


@pytest.mark.parametrize("bad_stale", [-0.1, -1, True, False, float("nan"), float("inf")])
def test_invalid_stale_ttl_rejected(bad_stale):
    cache = SingleFlightCache(MemoryStore())
    with pytest.raises(ValueError):
        cache.get_or_load("k", lambda: 1, ttl=1.0, stale_ttl=bad_stale)


def test_single_flight_coalesces_concurrent_callers():
    clk = ManualClock(10.0)
    stats = CacheStats()
    cache = SingleFlightCache(MemoryStore(), clock=clk, stats=stats)

    entered = threading.Event()
    release = threading.Event()
    load_count = 0
    count_lock = threading.Lock()

    def loader():
        nonlocal load_count
        with count_lock:
            load_count += 1
        entered.set()
        assert release.wait(timeout=5.0)
        return "fresh-value"

    results = []
    errors = []

    def worker():
        try:
            results.append(cache.get_or_load("hot", loader, ttl=30.0))
        except BaseException as exc:
            errors.append(exc)

    leader = threading.Thread(target=worker)
    leader.start()
    assert entered.wait(timeout=5.0)

    waiters = [threading.Thread(target=worker) for _ in range(9)]
    for t in waiters:
        t.start()

    # Give waiters a moment to queue on the flight event before releasing
    deadline = time.monotonic() + 2.0
    while stats.snapshot()["coalesced"] < 9 and time.monotonic() < deadline:
        time.sleep(0.01)

    release.set()
    leader.join(timeout=5.0)
    for t in waiters:
        t.join(timeout=5.0)

    assert not errors
    assert results == ["fresh-value"] * 10
    assert load_count == 1
    snap = stats.snapshot()
    assert snap["misses"] == 1
    assert snap["loads"] == 1
    assert snap["coalesced"] == 9


def test_different_keys_do_not_block_each_other():
    cache = SingleFlightCache(MemoryStore(), clock=ManualClock(0.0))
    k1_entered = threading.Event()
    k1_release = threading.Event()

    def slow_k1():
        k1_entered.set()
        assert k1_release.wait(timeout=5.0)
        return "v1"

    t1 = threading.Thread(target=lambda: cache.get_or_load("k1", slow_k1, ttl=10.0))
    t1.start()
    assert k1_entered.wait(timeout=5.0)

    assert cache.get_or_load("k2", lambda: "v2", ttl=10.0) == "v2"
    k1_release.set()
    t1.join(timeout=5.0)


def test_stale_fallback_serves_leader_and_waiters_within_window():
    clk = ManualClock(100.0)
    stats = CacheStats()
    cache = SingleFlightCache(MemoryStore(), clock=clk, stats=stats)
    assert cache.get_or_load("k", lambda: "stale-v1", ttl=10.0, stale_ttl=5.0) == "stale-v1"

    clk.t = 112.0  # expired at 110.0, within stale window [110, 115)
    entered = threading.Event()
    release = threading.Event()

    def failing_loader():
        entered.set()
        assert release.wait(timeout=5.0)
        raise RuntimeError("origin 503")

    results = []
    t_leader = threading.Thread(target=lambda: results.append(cache.get_or_load("k", failing_loader, ttl=10.0, stale_ttl=5.0)))
    t_leader.start()
    assert entered.wait(timeout=5.0)
    t_waiter = threading.Thread(target=lambda: results.append(cache.get_or_load("k", failing_loader, ttl=10.0, stale_ttl=5.0)))
    t_waiter.start()

    deadline = time.monotonic() + 2.0
    while stats.snapshot()["coalesced"] < 1 and time.monotonic() < deadline:
        time.sleep(0.01)
    release.set()
    t_leader.join(timeout=5.0)
    t_waiter.join(timeout=5.0)

    assert results == ["stale-v1", "stale-v1"]
    snap = stats.snapshot()
    assert snap["loader_errors"] == 1
    assert snap["stale_fallbacks"] == 1
    assert snap["coalesced"] == 1


def test_stale_fallback_rejected_when_past_stale_window_and_clears_flight():
    clk = ManualClock(100.0)
    stats = CacheStats()
    cache = SingleFlightCache(MemoryStore(), clock=clk, stats=stats)
    assert cache.get_or_load("k", lambda: "v1", ttl=10.0, stale_ttl=5.0) == "v1"

    clk.t = 115.0  # exactly at expires_at + stale_ttl -> expired past stale window
    with pytest.raises(RuntimeError, match="boom"):
        cache.get_or_load("k", lambda: (_ for _ in ()).throw(RuntimeError("boom")), ttl=10.0, stale_ttl=5.0)

    assert stats.snapshot()["loader_errors"] == 1
    assert stats.snapshot()["stale_fallbacks"] == 0
    # Next call recovers cleanly without stuck flight
    assert cache.get_or_load("k", lambda: "v2", ttl=10.0, stale_ttl=5.0) == "v2"


def test_invalidation_fences_in_flight_write_and_detaches_new_callers():
    clk = ManualClock(10.0)
    stats = CacheStats()
    store = MemoryStore()
    cache = SingleFlightCache(store, clock=clk, stats=stats)

    first_entered = threading.Event()
    first_release = threading.Event()
    first_out = []

    def old_loader():
        first_entered.set()
        assert first_release.wait(timeout=5.0)
        return "stale-gen1"

    t_old = threading.Thread(target=lambda: first_out.append(cache.get_or_load("k", old_loader, ttl=20.0)))
    t_old.start()
    assert first_entered.wait(timeout=5.0)

    # Invalidate while old_loader is in flight
    assert cache.invalidate("k") is False

    # A caller arriving AFTER invalidate must start a fresh load instead of coalescing onto old_loader
    assert cache.get_or_load("k", lambda: "fresh-gen2", ttl=20.0) == "fresh-gen2"
    assert store.get_entry("k").value == "fresh-gen2"

    # Now let old_loader finish: it must be fenced and NOT overwrite fresh-gen2
    first_release.set()
    t_old.join(timeout=5.0)

    assert first_out == ["stale-gen1"]
    assert store.get_entry("k").value == "fresh-gen2"
    snap = stats.snapshot()
    assert snap["fenced_writes"] == 1
    assert snap["loads"] == 2


def test_invalidation_prevents_stale_fallback_on_failure():
    clk = ManualClock(10.0)
    stats = CacheStats()
    store = MemoryStore()
    cache = SingleFlightCache(store, clock=clk, stats=stats)
    assert cache.get_or_load("k", lambda: "old", ttl=5.0, stale_ttl=10.0) == "old"

    clk.t = 16.0  # within stale_ttl
    entered = threading.Event()
    release = threading.Event()

    def failing():
        entered.set()
        assert release.wait(timeout=5.0)
        raise ConnectionError("down")

    errs = []
    t = threading.Thread(
        target=lambda: _capture(errs, lambda: cache.get_or_load("k", failing, ttl=5.0, stale_ttl=10.0))
    )
    t.start()
    assert entered.wait(timeout=5.0)
    assert cache.invalidate("k") is True
    release.set()
    t.join(timeout=5.0)

    assert len(errs) == 1 and isinstance(errs[0], ConnectionError)
    assert stats.snapshot()["stale_fallbacks"] == 0


def _capture(out, fn):
    try:
        fn()
    except BaseException as exc:
        out.append(exc)
