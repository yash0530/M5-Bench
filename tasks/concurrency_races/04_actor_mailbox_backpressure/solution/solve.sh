#!/usr/bin/env bash
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

cat > src/actorsys/dispatcher.py <<'PYEOF'
"""Bounded async partitioned actor dispatcher with per-key FIFO, backpressure, and graceful drain."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Hashable


class DispatcherClosedError(Exception):
    pass


@dataclass
class DispatcherStats:
    accepted: int = 0
    processed: int = 0
    failed: int = 0
    rejected: int = 0
    max_mailbox_depth: int = 0


class _Partition:
    def __init__(self) -> None:
        self.queue: deque[tuple[Hashable, Any, asyncio.Future[Any]]] = deque()
        self.cond = asyncio.Condition()


class PartitionedDispatcher:
    def __init__(
        self,
        handler: Callable[[Hashable, Any], Awaitable[Any]],
        *,
        num_partitions: int = 4,
        mailbox_size: int = 16,
    ) -> None:
        if num_partitions < 1:
            raise ValueError("num_partitions must be >= 1")
        if mailbox_size < 1:
            raise ValueError("mailbox_size must be >= 1")
        self._handler = handler
        self.num_partitions = num_partitions
        self.mailbox_size = mailbox_size
        self._partitions = [_Partition() for _ in range(num_partitions)]
        self._workers: list[asyncio.Task[None]] = []
        self._state = "RUNNING"  # RUNNING -> DRAINING -> CLOSED
        self._started = False
        self.stats = DispatcherStats()

    async def __aenter__(self) -> PartitionedDispatcher:
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.drain()

    def partition_for(self, key: Hashable) -> int:
        return hash(key) % self.num_partitions

    def partition_depth(self, partition_id: int) -> int:
        if not 0 <= partition_id < self.num_partitions:
            raise IndexError(partition_id)
        return len(self._partitions[partition_id].queue)

    def total_queued(self) -> int:
        return sum(len(p.queue) for p in self._partitions)

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        for part in self._partitions:
            self._workers.append(asyncio.create_task(self._worker(part)))

    async def _worker(self, part: _Partition) -> None:
        while True:
            async with part.cond:
                while not part.queue and self._state == "RUNNING":
                    await part.cond.wait()
                if not part.queue and self._state != "RUNNING":
                    return
                key, payload, fut = part.queue.popleft()
                # Wake producers suspended on full-mailbox backpressure.
                part.cond.notify_all()

            try:
                result = await self._handler(key, payload)
            except BaseException as exc:
                if isinstance(exc, asyncio.CancelledError):
                    raise
                self.stats.failed += 1
                if not fut.done():
                    fut.set_exception(exc)
            else:
                self.stats.processed += 1
                if not fut.done():
                    fut.set_result(result)

    async def submit(self, key: Hashable, payload: Any) -> asyncio.Future[Any]:
        if self._state != "RUNNING":
            self.stats.rejected += 1
            raise DispatcherClosedError("dispatcher is draining or closed")

        await self.start()
        part = self._partitions[self.partition_for(key)]
        loop = asyncio.get_running_loop()

        async with part.cond:
            while len(part.queue) >= self.mailbox_size and self._state == "RUNNING":
                await part.cond.wait()
            if self._state != "RUNNING":
                self.stats.rejected += 1
                raise DispatcherClosedError("dispatcher is draining or closed")
            fut: asyncio.Future[Any] = loop.create_future()
            part.queue.append((key, payload, fut))
            self.stats.accepted += 1
            depth = len(part.queue)
            if depth > self.stats.max_mailbox_depth:
                self.stats.max_mailbox_depth = depth
            part.cond.notify_all()
            return fut

    async def drain(self) -> None:
        if self._state == "CLOSED":
            return
        if self._state == "RUNNING":
            self._state = "DRAINING"
        for part in self._partitions:
            async with part.cond:
                part.cond.notify_all()
        if self._workers:
            await asyncio.gather(*self._workers)
        self._state = "CLOSED"
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for per-key FIFO ordering and full-mailbox drain without deadlock."""

import asyncio

from actorsys import PartitionedDispatcher


def test_per_key_fifo_and_full_mailbox_drain():
    async def main():
        seen = []
        started = asyncio.Event()
        gate = asyncio.Event()

        async def handle(key, val):
            if val == 1:
                started.set()
                await gate.wait()
            seen.append(val)
            return val

        disp = PartitionedDispatcher(handle, num_partitions=2, mailbox_size=2)
        await disp.start()

        f1 = await disp.submit("same-key", 1)
        await started.wait()
        f2 = await disp.submit("same-key", 2)
        f3 = await disp.submit("same-key", 3)

        drain_task = asyncio.create_task(disp.drain())
        await asyncio.sleep(0)
        gate.set()

        await asyncio.wait_for(drain_task, timeout=2.0)
        assert await asyncio.gather(f1, f2, f3) == [1, 2, 3]
        assert seen == [1, 2, 3]

    asyncio.run(main())
PYEOF
