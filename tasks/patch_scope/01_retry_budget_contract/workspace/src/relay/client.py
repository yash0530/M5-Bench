"""High-level client used by the notification workers."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Protocol

from .errors import PermanentError, TransientError
from .retry import call_with_retry


class Transport(Protocol):
    def send(self, payload: dict) -> dict: ...


@dataclass
class RelayClient:
    transport: Transport
    max_attempts: int = 4
    base_delay: float = 0.2
    sleep: Callable[[float], None] = field(default=time.sleep, repr=False)

    def send(self, payload: dict) -> dict:
        if "to" not in payload:
            raise PermanentError("payload is missing 'to'")
        return call_with_retry(
            lambda: self.transport.send(payload),
            attempts=self.max_attempts,
            base_delay=self.base_delay,
            jitter=False,
            sleep=self.sleep,
        )

    def send_many(self, payloads: list[dict]) -> list[dict | Exception]:
        results: list[dict | Exception] = []
        for p in payloads:
            try:
                results.append(self.send(p))
            except (TransientError, PermanentError) as exc:
                results.append(exc)
        return results
