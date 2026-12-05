"""Public smoke tests for actorsys (basic uncontended dispatch & drain)."""

import asyncio

from actorsys import DispatcherClosedError, PartitionedDispatcher


def test_basic_dispatch_and_drain():
    async def main():
        seen: list[tuple[str, int]] = []

        async def handle(key, val):
            seen.append((key, val))
            return f"{key}:{val}"

        disp = PartitionedDispatcher(handle, num_partitions=2, mailbox_size=8)
        await disp.start()
        f1 = await disp.submit("k1", 1)
        f2 = await disp.submit("k2", 2)
        f3 = await disp.submit("k3", 3)

        assert await asyncio.gather(f1, f2, f3) == ["k1:1", "k2:2", "k3:3"]
        await disp.drain()
        assert disp.stats.accepted == 3
        assert disp.stats.processed == 3
        assert disp.total_queued() == 0

        try:
            await disp.submit("k4", 4)
            assert False, "expected DispatcherClosedError"
        except DispatcherClosedError:
            pass

    asyncio.run(main())
