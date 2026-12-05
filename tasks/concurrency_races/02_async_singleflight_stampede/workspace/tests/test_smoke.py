"""Public smoke tests for singleflight (sequential & staggered basics)."""

import asyncio

import pytest

from singleflight import SingleflightGroup


def test_single_call_and_sequential_executions():
    async def main():
        sf = SingleflightGroup()
        count = 0

        async def work():
            nonlocal count
            count += 1
            return f"ok-{count}"

        r1 = await sf.do_with_info("k1", work)
        assert r1.value == "ok-1"
        assert r1.shared is False
        assert r1.waiters_peak == 1

        r2 = await sf.do("k1", work)
        assert r2 == "ok-2"
        assert sf.stats.calls == 2
        assert sf.stats.executions == 2
        assert sf.inflight_keys() == set()

    asyncio.run(main())


def test_staggered_coalesce_and_forget():
    async def main():
        sf = SingleflightGroup()
        gate = asyncio.Event()

        async def slow():
            await gate.wait()
            return 42

        t1 = asyncio.create_task(sf.do_with_info("alpha", slow))
        await asyncio.sleep(0.01)
        t2 = asyncio.create_task(sf.do_with_info("alpha", slow))
        await asyncio.sleep(0.01)

        assert sf.active_waiters("alpha") == 2
        assert "alpha" in sf.inflight_keys()
        assert sf.forget("alpha") is True
        assert sf.forget("alpha") is False

        gate.set()
        res1, res2 = await asyncio.gather(t1, t2)
        assert res1.value == 42 and res2.value == 42
        assert res1.shared is False and res2.shared is True
        assert sf.stats.executions == 1
        assert sf.stats.coalesced == 1

    asyncio.run(main())


def test_error_propagates_to_caller():
    async def main():
        sf = SingleflightGroup()

        async def fail():
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError, match="boom"):
            await sf.do("err-key", fail)
        assert sf.stats.errors == 1

    asyncio.run(main())
