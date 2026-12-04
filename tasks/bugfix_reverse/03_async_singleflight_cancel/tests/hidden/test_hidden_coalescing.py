"""Hidden ground truth for coalesce cancellation/invalidation semantics."""
import asyncio

import pytest

from coalesce import CoalescingCache


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class Upstream:
    """Each call blocks on its own gate so tests control completion order."""

    def __init__(self, fail_on=()):
        self.calls = 0
        self.gates: list[asyncio.Event] = []
        self.fail_on = set(fail_on)

    async def __call__(self):
        self.calls += 1
        n = self.calls
        gate = asyncio.Event()
        self.gates.append(gate)
        await gate.wait()
        if n in self.fail_on:
            raise ConnectionError(f"call {n} failed")
        return f"value-{n}"


async def settle(n=10):
    for _ in range(n):
        await asyncio.sleep(0)


def run(coro):
    asyncio.run(coro)


def test_wait_for_timeout_of_first_caller_isolated():
    async def main():
        cache, up = CoalescingCache(ttl=30, clock=Clock()), Upstream()
        first = asyncio.create_task(asyncio.wait_for(cache.get("t", up), 0.01))
        await settle()
        others = [asyncio.create_task(cache.get("t", up)) for _ in range(3)]
        with pytest.raises(asyncio.TimeoutError):
            await first
        await settle()
        assert all(not o.done() for o in others)
        up.gates[0].set()
        assert await asyncio.gather(*others) == ["value-1"] * 3
        assert up.calls == 1
        assert await cache.get("t", up) == "value-1"
        assert up.calls == 1

    run(main())


def test_cancelling_a_follower_does_not_affect_leader():
    async def main():
        cache, up = CoalescingCache(ttl=30, clock=Clock()), Upstream()
        leader = asyncio.create_task(cache.get("t", up))
        await settle()
        follower = asyncio.create_task(cache.get("t", up))
        await settle()
        follower.cancel()
        await settle()
        assert follower.cancelled()
        up.gates[0].set()
        assert await leader == "value-1"
        assert up.calls == 1

    run(main())


def test_cancelled_caller_gets_cancelled_error_promptly():
    async def main():
        cache, up = CoalescingCache(ttl=30, clock=Clock()), Upstream()
        caller = asyncio.create_task(cache.get("t", up))
        await settle()
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        # load is still pending; finish it so the loop closes cleanly
        up.gates[0].set()
        await settle()

    run(main())


def test_all_callers_cancelled_load_still_warms_cache():
    async def main():
        cache, up = CoalescingCache(ttl=30, clock=Clock()), Upstream()
        callers = [asyncio.create_task(cache.get("t", up)) for _ in range(3)]
        await settle()
        for c in callers:
            c.cancel()
        await asyncio.gather(*callers, return_exceptions=True)
        assert all(c.cancelled() for c in callers)
        # a new caller during the still-running load joins it
        late = asyncio.create_task(cache.get("t", up))
        await settle()
        up.gates[0].set()
        assert await late == "value-1"
        assert up.calls == 1
        assert cache.peek("t") == "value-1"
        assert cache.inflight() == 0

    run(main())


def test_background_completion_without_any_waiter_is_cached():
    async def main():
        cache, up = CoalescingCache(ttl=30, clock=Clock()), Upstream()
        c = asyncio.create_task(cache.get("t", up))
        await settle()
        c.cancel()
        await asyncio.gather(c, return_exceptions=True)
        up.gates[0].set()
        await settle()
        assert cache.peek("t") == "value-1"
        assert await cache.get("t", up) == "value-1"
        assert up.calls == 1

    run(main())


def test_errors_shared_not_cached_and_retry_starts_new_load():
    async def main():
        cache, up = CoalescingCache(ttl=30, clock=Clock()), Upstream(fail_on={1})
        waiters = [asyncio.create_task(cache.get("t", up)) for _ in range(3)]
        await settle()
        up.gates[0].set()
        results = await asyncio.gather(*waiters, return_exceptions=True)
        assert all(isinstance(r, ConnectionError) for r in results)
        assert cache.peek("t") is None and cache.inflight() == 0
        nxt = asyncio.create_task(cache.get("t", up))
        await settle()
        up.gates[1].set()
        assert await nxt == "value-2"
        assert up.calls == 2

    run(main())


def test_error_after_everyone_cancelled_is_not_cached():
    async def main():
        cache, up = CoalescingCache(ttl=30, clock=Clock()), Upstream(fail_on={1})
        c = asyncio.create_task(cache.get("t", up))
        await settle()
        c.cancel()
        await asyncio.gather(c, return_exceptions=True)
        up.gates[0].set()
        await settle()
        assert cache.peek("t") is None and cache.inflight() == 0
        nxt = asyncio.create_task(cache.get("t", up))
        await settle()
        up.gates[1].set()
        assert await nxt == "value-2"

    run(main())


def test_invalidate_detaches_inflight_load():
    async def main():
        cache, up = CoalescingCache(ttl=30, clock=Clock()), Upstream()
        stale_reader = asyncio.create_task(cache.get("t", up))
        await settle()
        cache.invalidate("t")
        fresh_reader = asyncio.create_task(cache.get("t", up))
        await settle()
        assert up.calls == 2, "get() after invalidate() must start a fresh load"
        # stale load finishes *after* the fresh one: it must not overwrite it
        up.gates[1].set()
        assert await fresh_reader == "value-2"
        up.gates[0].set()
        assert await stale_reader == "value-1"
        await settle()
        assert cache.peek("t") == "value-2"
        assert await cache.get("t", up) == "value-2"
        assert up.calls == 2

    run(main())


def test_invalidate_with_stale_load_finishing_first():
    async def main():
        cache, up = CoalescingCache(ttl=30, clock=Clock()), Upstream()
        stale_reader = asyncio.create_task(cache.get("t", up))
        await settle()
        cache.invalidate("t")
        up.gates[0].set()
        assert await stale_reader == "value-1"
        await settle()
        assert cache.peek("t") is None, "a load detached by invalidate() must not be cached"
        nxt = asyncio.create_task(cache.get("t", up))
        await settle()
        up.gates[1].set()
        assert await nxt == "value-2"
        assert cache.peek("t") == "value-2"

    run(main())


def test_ttl_starts_when_load_completes():
    async def main():
        clock = Clock()
        cache, up = CoalescingCache(ttl=10, clock=clock), Upstream()
        reader = asyncio.create_task(cache.get("t", up))
        await settle()
        clock.t = 100.0
        up.gates[0].set()
        await reader
        clock.t = 109.0
        assert cache.peek("t") == "value-1"
        clock.t = 110.0
        assert cache.peek("t") is None

    run(main())


def test_independent_keys_do_not_coalesce():
    async def main():
        cache, up = CoalescingCache(ttl=30, clock=Clock()), Upstream()
        a = asyncio.create_task(cache.get("a", up))
        b = asyncio.create_task(cache.get("b", up))
        await settle()
        assert up.calls == 2 and cache.inflight() == 2
        for g in up.gates:
            g.set()
        assert sorted(await asyncio.gather(a, b)) == ["value-1", "value-2"]

    run(main())


def test_hit_path_and_stats_unchanged():
    async def main():
        cache, up = CoalescingCache(ttl=30, clock=Clock()), Upstream()
        tasks = [asyncio.create_task(cache.get("t", up)) for _ in range(4)]
        await settle()
        up.gates[0].set()
        await asyncio.gather(*tasks)
        await cache.get("t", up)
        s = cache.stats
        assert (s.misses, s.coalesced, s.hits, s.loads, s.errors) == (1, 3, 1, 1, 0)

    run(main())
