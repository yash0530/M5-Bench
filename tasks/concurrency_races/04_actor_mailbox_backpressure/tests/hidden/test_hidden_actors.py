"""Hidden tests for per-key FIFO ordering, bounded backpressure, and deadlock-free drain."""

import asyncio

import pytest

from actorsys import DispatcherClosedError, PartitionedDispatcher


async def _settle(turns: int = 8) -> None:
    for _ in range(turns):
        await asyncio.sleep(0)


def test_per_key_strict_fifo_even_when_first_message_is_slower():
    async def main():
        order: dict[str, list[int]] = {"alpha": [], "beta": []}
        alpha_m1_started = asyncio.Event()
        release_alpha_m1 = asyncio.Event()

        async def handle(key, seq):
            if key == "alpha" and seq == 1:
                alpha_m1_started.set()
                await release_alpha_m1.wait()
            order[key].append(seq)
            return seq

        disp = PartitionedDispatcher(handle, num_partitions=4, mailbox_size=8)
        await disp.start()

        f1 = await disp.submit("alpha", 1)
        await alpha_m1_started.wait()
        # Submit more alpha messages while alpha/1 is blocked; beta must not block.
        f2 = await disp.submit("alpha", 2)
        f3 = await disp.submit("alpha", 3)
        fb = await disp.submit("beta", 10)
        await _settle()

        # Release alpha/1; alpha/2 and alpha/3 must only run AFTER alpha/1 completes.
        release_alpha_m1.set()
        assert await asyncio.wait_for(asyncio.gather(f1, f2, f3, fb), timeout=2.0) == [1, 2, 3, 10]
        assert order["alpha"] == [1, 2, 3]
        assert order["beta"] == [10]
        await asyncio.wait_for(disp.drain(), timeout=2.0)

    asyncio.run(main())


def test_full_mailbox_backpressure_and_drain_never_drops_shutdown():
    async def main():
        gate = asyncio.Event()
        processed: list[int] = []

        async def handle(key, val):
            await gate.wait()
            processed.append(val)
            return val

        # Single partition, mailbox_size=3 -> 4th submit must suspend on backpressure.
        disp = PartitionedDispatcher(handle, num_partitions=1, mailbox_size=3)
        await disp.start()

        # Submit 1 message so worker pops it and blocks on gate, leaving mailbox empty,
        # then fill all 3 mailbox slots completely!
        f0 = await disp.submit("k", 0)
        await _settle()
        f1 = await disp.submit("k", 1)
        f2 = await disp.submit("k", 2)
        f3 = await disp.submit("k", 3)
        assert disp.partition_depth(0) == 3

        # 5th message must block on backpressure until worker makes room.
        blocked_submit = asyncio.create_task(disp.submit("k", 4))
        await _settle()
        assert not blocked_submit.done()
        assert disp.stats.max_mailbox_depth <= 3

        # Initiate drain WHILE mailbox is 100% full AND a producer is blocked in submit().
        drain_task = asyncio.create_task(disp.drain())
        await _settle()

        # Blocked producer must reject immediately with DispatcherClosedError (no deadlock).
        with pytest.raises(DispatcherClosedError):
            await asyncio.wait_for(blocked_submit, timeout=2.0)

        # Unblock worker; all 4 accepted messages (0, 1, 2, 3) must complete in order and drain finishes.
        gate.set()
        await asyncio.wait_for(drain_task, timeout=2.0)
        assert await asyncio.gather(f0, f1, f2, f3) == [0, 1, 2, 3]
        assert processed == [0, 1, 2, 3]
        assert disp.stats.accepted == 4
        assert disp.stats.processed == 4
        assert disp.stats.rejected >= 1
        assert disp.total_queued() == 0

    asyncio.run(main())


def test_handler_exception_does_not_wedge_worker_or_drain():
    async def main():
        async def handle(key, val):
            if val == "bad":
                raise ValueError("bad payload")
            return f"ok:{val}"

        disp = PartitionedDispatcher(handle, num_partitions=2, mailbox_size=4)
        await disp.start()

        f1 = await disp.submit("same", "bad")
        f2 = await disp.submit("same", "good")
        await asyncio.wait_for(disp.drain(), timeout=2.0)

        with pytest.raises(ValueError, match="bad payload"):
            await f1
        assert await f2 == "ok:good"
        assert disp.stats.failed == 1
        assert disp.stats.processed == 1

    asyncio.run(main())


def test_concurrent_drain_and_context_manager_idempotent():
    async def main():
        results = []

        async def handle(key, val):
            await asyncio.sleep(0)
            results.append((key, val))
            return val

        async with PartitionedDispatcher(handle, num_partitions=4, mailbox_size=4) as disp:
            futs = [await disp.submit(f"k-{i % 4}", i) for i in range(20)]
            assert await asyncio.wait_for(asyncio.gather(*futs), timeout=3.0) == list(range(20))

        # Additional concurrent drain() calls after exit must return cleanly.
        await asyncio.wait_for(asyncio.gather(disp.drain(), disp.drain()), timeout=2.0)
        assert len(results) == 20
        assert disp.stats.max_mailbox_depth <= 4

    asyncio.run(main())
