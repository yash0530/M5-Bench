"""Inbound webhook signature verifier."""
from __future__ import annotations

import time
from typing import Callable

from .crypto import compute_signature, constant_time_compare
from .errors import SignatureMismatchError, TimestampExpiredError
from .parser import parse_signature_header


class WebhookVerifier:
    """Verify incoming webhook payloads against a signing secret."""

    def __init__(
        self,
        secret: str | bytes,
        *,
        tolerance: int | None = 300,
        clock: Callable[[], float] = time.time,
    ) -> None:
        raw = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
        if not raw:
            raise ValueError("secret must not be empty")
        self._secret = raw
        self.tolerance = tolerance
        self.clock = clock

    def verify(self, payload: bytes | str, header: str) -> int:
        """Verify ``payload`` against ``header`` and return the verified timestamp."""
        parsed = parse_signature_header(header)
        if self.tolerance is not None:
            if self.clock() - parsed.timestamp > self.tolerance:
                raise TimestampExpiredError("webhook timestamp outside tolerance")

        data = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
        expected = compute_signature(self._secret, parsed.timestamp, data)
        if not constant_time_compare(expected, parsed.signatures[0]):
            raise SignatureMismatchError("signature mismatch")
        return parsed.timestamp
