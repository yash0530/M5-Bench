"""Retry loop used by every outbound relay call."""
from __future__ import annotations

import random
import time
from typing import Callable, TypeVar

from .backoff import exponential, full_jitter
from .errors import TransientError

T = TypeVar("T")
OnRetry = Callable[[int, float, BaseException], None]


def call_with_retry(
    fn: Callable[[], T],
    *,
    attempts: int = 5,
    base_delay: float = 0.1,
    max_delay: float = 5.0,
    jitter: bool = True,
    retry_on: tuple[type[BaseException], ...] = (TransientError,),
    sleep: Callable[[float], None] = time.sleep,
    rng: Callable[[], float] = random.random,
    on_retry: OnRetry | None = None,
) -> T:
    """Call ``fn`` until it succeeds, retrying exceptions listed in ``retry_on``.

    * ``attempts`` is the total number of calls (``attempts=1`` disables retries).
    * Before retry ``n`` (1-based) we wait ``exponential(n, base_delay, max_delay)``,
      optionally passed through ``full_jitter``; a ``retry_after`` hint on the
      exception raises the wait to at least that value.
    * ``on_retry(attempt, delay, exc)`` is invoked right before each wait.
    * Exceptions not in ``retry_on`` propagate immediately. When attempts are
      exhausted the last exception is re-raised unchanged.
    """
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except retry_on as exc:
            if attempt == attempts:
                raise
            delay = exponential(attempt, base_delay, max_delay)
            if jitter:
                delay = full_jitter(delay, rng)
            hint = getattr(exc, "retry_after", None)
            if hint is not None:
                delay = max(delay, hint)
            if on_retry is not None:
                on_retry(attempt, delay, exc)
            sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover
