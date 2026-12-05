"""Bounded async partitioned actor dispatcher (buggy initial version)."""

from __future__ import annotations

import asyncio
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


_STOP = object()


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
        self._queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=mailbox_size)
        self._workers: list[asyncio.Task[None]] = []
        self._closed = False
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
        return self._queue.qsize() if partition_id == 0 else 0

    def total_queued(self) -> int:
        return self._queue.qsize()

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        for _ in range(self.num_partitions):
            self._workers.append(asyncio.create_task(self._worker()))

    async def _worker(self) -> None:
        # Bug 1: shared queue with competing workers executes same-key messages out of order.
        # Bug 3: unhandled handler exception kills worker and stalls drain().
        while True:
            item = await self._queue.get()
            if item is _STOP:
                return
            key, payload, fut = item
            result = await self._handler(key, payload)
            self.stats.processed += 1
            if not fut.done():
                fut.set_result(result)

    async def submit(self, key: Hashable, payload: Any) -> asyncio.Future[Any]:
        if self._closed:
            self.stats.rejected += 1
            raise DispatcherClosedError("dispatcher is closed")
        await self.start()
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        # Bug 2a: blocked put() is never aborted on drain().
        await self._queue.put((key, payload, fut))
        self.stats.accepted += 1
        depth = self._queue.qsize()
        if depth > self.stats.max_mailbox_depth:
            self.stats.max_mailbox_depth = depth
        return fut

    async def drain(self) -> None:
        if self._closed:
            return
        self._closed = True
        if not self._started:
            return
        # Bug 2b: put_nowait(_STOP) silently drops shutdown sentinels when queue is full!
        for _ in self._workers:
            try:
                self._queue.put_nowait(_STOP)
            except asyncio.QueueFull:
                pass
        await asyncio.gather(*self._workers)
