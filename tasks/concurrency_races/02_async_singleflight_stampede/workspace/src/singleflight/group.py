"""Asyncio singleflight request coalescer (buggy initial version)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Awaitable, Callable, Generic, Hashable, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class FlightResult(Generic[T]):
    value: T
    shared: bool
    waiters_peak: int


@dataclass
class FlightStats:
    calls: int = 0
    executions: int = 0
    coalesced: int = 0
    errors: int = 0
    cancellations: int = 0


class _Flight(Generic[T]):
    def __init__(self, task: asyncio.Task[T]) -> None:
        self.task = task
        self.waiters = 0
        self.waiters_peak = 0


class SingleflightGroup:
    def __init__(self) -> None:
        self._flights: dict[Hashable, _Flight] = {}
        self._error_cache: dict[Hashable, BaseException] = {}
        self.stats = FlightStats()

    def active_waiters(self, key: Hashable) -> int:
        flight = self._flights.get(key)
        return 0 if flight is None else flight.waiters

    def inflight_keys(self) -> set[Hashable]:
        return set(self._flights.keys())

    def forget(self, key: Hashable) -> bool:
        return self._flights.pop(key, None) is not None

    async def do(self, key: Hashable, fn: Callable[[], Awaitable[T]]) -> T:
        res = await self.do_with_info(key, fn)
        return res.value

    async def do_with_info(
        self, key: Hashable, fn: Callable[[], Awaitable[T]]
    ) -> FlightResult[T]:
        self.stats.calls += 1

        # Bug 3: stale error cache keeps re-raising old failures forever.
        cached_err = self._error_cache.get(key)
        if cached_err is not None:
            raise cached_err

        flight = self._flights.get(key)
        if flight is not None:
            shared = True
            self.stats.coalesced += 1
        else:
            # Bug 1: yielding before registering allows thundering-herd races.
            await asyncio.sleep(0)
            shared = False
            self.stats.executions += 1

            async def _runner() -> T:
                try:
                    return await fn()
                except BaseException as exc:
                    if not isinstance(exc, asyncio.CancelledError):
                        self.stats.errors += 1
                        self._error_cache[key] = exc
                    raise
                finally:
                    if self._flights.get(key) is flight:
                        self._flights.pop(key, None)

            task = asyncio.create_task(_runner())
            flight = _Flight(task)
            self._flights[key] = flight

        flight.waiters += 1
        if flight.waiters > flight.waiters_peak:
            flight.waiters_peak = flight.waiters

        # Bug 2: directly awaiting shared task propagates waiter cancellation to all peers.
        try:
            value = await flight.task
            return FlightResult(value=value, shared=shared, waiters_peak=flight.waiters_peak)
        except asyncio.CancelledError:
            self.stats.cancellations += 1
            raise
        finally:
            flight.waiters -= 1
