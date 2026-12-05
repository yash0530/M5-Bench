#!/usr/bin/env bash
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

cat > src/singleflight/group.py <<'PYEOF'
"""Ref-counted shielded asyncio singleflight request coalescer."""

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
    def __init__(self) -> None:
        self.task: asyncio.Task[T] | None = None
        self.waiters = 0
        self.waiters_peak = 0


def _consume_task_exception(task: asyncio.Task[object]) -> None:
    if not task.cancelled():
        task.exception()


class SingleflightGroup:
    def __init__(self) -> None:
        self._flights: dict[Hashable, _Flight] = {}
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

        # Atomic synchronous lookup-or-create (no await before registering flight).
        flight = self._flights.get(key)
        if flight is not None:
            shared = True
            self.stats.coalesced += 1
        else:
            shared = False
            self.stats.executions += 1
            flight = _Flight()
            self._flights[key] = flight

            async def _runner(active_flight: _Flight[T] = flight) -> T:
                try:
                    return await fn()
                except BaseException as exc:
                    if not isinstance(exc, asyncio.CancelledError):
                        self.stats.errors += 1
                    raise
                finally:
                    if self._flights.get(key) is active_flight:
                        self._flights.pop(key, None)

            task = asyncio.create_task(_runner())
            task.add_done_callback(_consume_task_exception)
            flight.task = task

        flight.waiters += 1
        if flight.waiters > flight.waiters_peak:
            flight.waiters_peak = flight.waiters

        assert flight.task is not None
        try:
            value = await asyncio.shield(flight.task)
            return FlightResult(
                value=value,
                shared=shared,
                waiters_peak=flight.waiters_peak,
            )
        except asyncio.CancelledError:
            self.stats.cancellations += 1
            raise
        finally:
            flight.waiters -= 1
            if flight.waiters == 0 and not flight.task.done():
                if self._flights.get(key) is flight:
                    self._flights.pop(key, None)
                flight.task.cancel()
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for singleflight stampede, cancellation isolation, and error recovery."""

import asyncio

import pytest

from singleflight import SingleflightGroup


async def _settle(turns: int = 5) -> None:
    for _ in range(turns):
        await asyncio.sleep(0)


def test_burst_coalescing_and_waiter_cancellation_isolation():
    async def main():
        sf = SingleflightGroup()
        gate = asyncio.Event()
        runs = 0

        async def fetch():
            nonlocal runs
            runs += 1
            await gate.wait()
            return "ok"

        w1 = asyncio.create_task(sf.do("k", fetch))
        w2 = asyncio.create_task(sf.do("k", fetch))
        w3 = asyncio.create_task(sf.do("k", fetch))
        await _settle()
        assert runs == 1

        w1.cancel()
        with pytest.raises(asyncio.CancelledError):
            await w1

        gate.set()
        assert await asyncio.gather(w2, w3) == ["ok", "ok"]
        assert runs == 1

    asyncio.run(main())


def test_transient_error_not_cached():
    async def main():
        sf = SingleflightGroup()
        n = 0

        async def flaky():
            nonlocal n
            n += 1
            if n == 1:
                raise RuntimeError("transient")
            return "healthy"

        with pytest.raises(RuntimeError):
            await sf.do("svc", flaky)
        assert await sf.do("svc", flaky) == "healthy"

    asyncio.run(main())
PYEOF
