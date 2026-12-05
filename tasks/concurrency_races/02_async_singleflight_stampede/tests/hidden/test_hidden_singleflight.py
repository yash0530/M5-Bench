"""Hidden tests for thundering-herd, shielded cancellation, ref-counting, and error recovery."""

import asyncio

import pytest

from singleflight import SingleflightGroup


async def _settle(turns: int = 8) -> None:
    for _ in range(turns):
        await asyncio.sleep(0)


def test_thundering_herd_50_concurrent_callers_coalesce_to_one_execution():
    async def main():
        sf = SingleflightGroup()
        gate = asyncio.Event()
        started = 0

        async def work():
            nonlocal started
            started += 1
            await gate.wait()
            return "payload"

        tasks = [asyncio.create_task(sf.do_with_info("hot-key", work)) for _ in range(50)]
        await _settle()
        assert started == 1, f"Thundering herd: expected 1 execution, got {started}"
        assert sf.active_waiters("hot-key") == 50

        gate.set()
        results = await asyncio.gather(*tasks)
        assert all(r.value == "payload" for r in results)
        assert sum(1 for r in results if not r.shared) == 1
        assert sum(1 for r in results if r.shared) == 49
        assert all(r.waiters_peak == 50 for r in results)
        assert sf.stats.executions == 1
        assert sf.stats.coalesced == 49
        assert sf.active_waiters("hot-key") == 0
        assert sf.inflight_keys() == set()

    asyncio.run(main())


def test_cancelling_waiter_1_does_not_break_waiter_2():
    async def main():
        sf = SingleflightGroup()
        gate = asyncio.Event()
        underlying_cancelled = False

        async def work():
            nonlocal underlying_cancelled
            try:
                await gate.wait()
                return "survived"
            except asyncio.CancelledError:
                underlying_cancelled = True
                raise

        w1 = asyncio.create_task(sf.do("k", work))
        w2 = asyncio.create_task(sf.do("k", work))
        w3 = asyncio.create_task(sf.do("k", work))
        await _settle()
        assert sf.active_waiters("k") == 3

        w1.cancel()
        with pytest.raises(asyncio.CancelledError):
            await w1

        await _settle()
        assert not underlying_cancelled
        assert sf.active_waiters("k") == 2
        assert not w2.done() and not w3.done()

        gate.set()
        assert await asyncio.gather(w2, w3) == ["survived", "survived"]
        assert sf.stats.cancellations == 1
        assert sf.stats.executions == 1

    asyncio.run(main())


def test_cancelling_all_waiters_cancels_underlying_flight_and_detaches():
    async def main():
        sf = SingleflightGroup()
        gate = asyncio.Event()
        cancelled_count = 0
        calls = 0

        async def work():
            nonlocal cancelled_count, calls
            calls += 1
            try:
                await gate.wait()
                return f"res-{calls}"
            except asyncio.CancelledError:
                cancelled_count += 1
                raise

        w1 = asyncio.create_task(sf.do("drop", work))
        w2 = asyncio.create_task(sf.do("drop", work))
        await _settle()
        assert sf.active_waiters("drop") == 2

        w1.cancel()
        await _settle()
        assert cancelled_count == 0
        assert sf.active_waiters("drop") == 1

        w2.cancel()
        res = await asyncio.gather(w1, w2, return_exceptions=True)
        assert all(isinstance(r, asyncio.CancelledError) for r in res)
        await _settle()

        assert cancelled_count == 1, "Underlying task must cancel once ref-count reaches 0"
        assert sf.active_waiters("drop") == 0
        assert sf.inflight_keys() == set()

        # New caller starts a fresh execution cleanly.
        gate.set()
        assert await sf.do("drop", work) == "res-2"
        assert calls == 2

    asyncio.run(main())


def test_no_stale_error_caching_across_retries():
    async def main():
        sf = SingleflightGroup()
        gate = asyncio.Event()
        attempt = 0

        async def flaky():
            nonlocal attempt
            attempt += 1
            cur = attempt
            await gate.wait()
            if cur == 1:
                raise ValueError("transient upstream failure")
            return f"recovered-{cur}"

        waiters = [asyncio.create_task(sf.do("flaky", flaky)) for _ in range(4)]
        await _settle()
        gate.set()
        outcomes = await asyncio.gather(*waiters, return_exceptions=True)
        assert all(isinstance(o, ValueError) for o in outcomes)
        assert sf.stats.errors == 1
        assert sf.inflight_keys() == set()

        # Next call must NOT get cached ValueError; it must run attempt 2.
        res = await sf.do("flaky", flaky)
        assert res == "recovered-2"
        assert attempt == 2
        assert sf.stats.executions == 2
        assert sf.stats.errors == 1

    asyncio.run(main())


def test_forget_allows_new_flight_while_old_waiters_finish():
    async def main():
        sf = SingleflightGroup()
        g1 = asyncio.Event()
        g2 = asyncio.Event()
        gates = [g1, g2]
        idx = 0

        async def work():
            nonlocal idx
            my_idx = idx
            idx += 1
            await gates[my_idx].wait()
            return f"gen-{my_idx + 1}"

        old_w = asyncio.create_task(sf.do("cfg", work))
        await _settle()
        assert sf.forget("cfg") is True
        assert "cfg" not in sf.inflight_keys()

        new_w = asyncio.create_task(sf.do("cfg", work))
        await _settle()
        assert idx == 2

        g2.set()
        assert await new_w == "gen-2"
        g1.set()
        assert await old_w == "gen-1"
        assert sf.inflight_keys() == set()

    asyncio.run(main())
