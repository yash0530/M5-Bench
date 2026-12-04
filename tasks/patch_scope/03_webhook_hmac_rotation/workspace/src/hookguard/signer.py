"""Outbound webhook signer (shared with dispatcher; do not modify)."""
from __future__ import annotations

import time
from typing import Callable, Sequence

from .crypto import compute_signature


class WebhookSigner:
    """Produces ``t=<ts>,v1=<hex>`` signature headers."""

    def __init__(self, secret: str | bytes, *, clock: Callable[[], float] = time.time) -> None:
        raw = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
        if not raw:
            raise ValueError("secret must not be empty")
        self._secret = raw
        self._clock = clock

    def sign(self, payload: bytes | str, *, timestamp: int | None = None) -> str:
        ts = int(self._clock()) if timestamp is None else timestamp
        data = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
        sig = compute_signature(self._secret, ts, data)
        return f"t={ts},v1={sig}"

    def sign_many(
        self,
        payload: bytes | str,
        secrets: Sequence[str | bytes],
        *,
        timestamp: int | None = None,
    ) -> str:
        ts = int(self._clock()) if timestamp is None else timestamp
        data = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
        all_secrets = [self._secret] + [
            s.encode("utf-8") if isinstance(s, str) else bytes(s) for s in secrets
        ]
        parts = [f"t={ts}"] + [f"v1={compute_signature(sec, ts, data)}" for sec in all_secrets]
        return ",".join(parts)
