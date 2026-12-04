#!/usr/bin/env bash
# Oracle for HG-209: dual-key HMAC rotation, forward-compatible parser & skew guard.
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path

Path("src/hookguard/parser.py").write_text('''"""Parser for webhook signature headers."""
from __future__ import annotations

import string
from dataclasses import dataclass

from .errors import MalformedHeaderError

_HEX_DIGITS = frozenset(string.hexdigits)


@dataclass(frozen=True)
class ParsedSignature:
    """Parsed timestamp and ``v1`` signature digests from a header."""

    timestamp: int
    signatures: tuple[str, ...]


def parse_signature_header(header: str) -> ParsedSignature:
    """Parse ``t=<unix_ts>,v1=<hex>,...`` signature headers."""
    if not isinstance(header, str) or not header.strip():
        raise MalformedHeaderError("signature header is empty")

    timestamp: int | None = None
    v1_sigs: list[str] = []

    for item in header.split(","):
        item = item.strip()
        if not item or "=" not in item:
            raise MalformedHeaderError(f"invalid segment: {item!r}")
        key, value = item.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            raise MalformedHeaderError("empty key in signature header")
        if key == "t":
            if timestamp is not None:
                raise MalformedHeaderError("duplicate timestamp")
            if not value or not value.isascii() or not value.isdigit():
                raise MalformedHeaderError("invalid timestamp")
            timestamp = int(value)
        elif key == "v1":
            if len(value) != 64 or not all(ch in _HEX_DIGITS for ch in value):
                raise MalformedHeaderError("invalid v1 signature digest")
            v1_sigs.append(value.lower())
        else:
            # Ignore unknown schemes (e.g. v0, v2) for forward compatibility.
            continue

    if timestamp is None or not v1_sigs:
        raise MalformedHeaderError("header missing t or v1")
    return ParsedSignature(timestamp=timestamp, signatures=tuple(v1_sigs))
''')

Path("src/hookguard/verifier.py").write_text('''"""Inbound webhook signature verifier with secret rotation support."""
from __future__ import annotations

import time
from typing import Callable, Sequence

from .crypto import compute_signature, constant_time_compare
from .errors import SignatureMismatchError, TimestampExpiredError
from .parser import parse_signature_header


def _encode_secret(secret: str | bytes, label: str) -> bytes:
    raw = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
    if not raw:
        raise ValueError(f"{label} must not be empty")
    return raw


class WebhookVerifier:
    """Verify incoming webhook payloads against primary and rotated secrets."""

    def __init__(
        self,
        secret: str | bytes,
        *,
        tolerance: int | None = 300,
        clock: Callable[[], float] = time.time,
        previous_secrets: Sequence[str | bytes] = (),
    ) -> None:
        if tolerance is not None:
            if isinstance(tolerance, bool) or not isinstance(tolerance, int) or tolerance < 0:
                raise ValueError("tolerance must be a non-negative int or None")
        primary = _encode_secret(secret, "secret")
        previous = tuple(_encode_secret(s, "previous secret") for s in previous_secrets)
        self._secrets = (primary, *previous)
        self.tolerance = tolerance
        self.clock = clock

    def verify(self, payload: bytes | str, header: str) -> int:
        """Verify ``payload`` against ``header`` and return the verified timestamp."""
        parsed = parse_signature_header(header)
        if self.tolerance is not None:
            if abs(self.clock() - parsed.timestamp) > self.tolerance:
                raise TimestampExpiredError("webhook timestamp outside tolerance")

        data = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
        matched = False
        for secret in self._secrets:
            expected = compute_signature(secret, parsed.timestamp, data)
            for sig in parsed.signatures:
                if constant_time_compare(expected, sig):
                    matched = True
        if not matched:
            raise SignatureMismatchError("signature mismatch")
        return parsed.timestamp
''')

changelog = Path("CHANGELOG.md")
text = changelog.read_text()
old = "## [Unreleased]\n"
assert text.count(old) == 1
changelog.write_text(
    text.replace(
        old,
        "## [Unreleased]\n\n### Added\n"
        "- `WebhookVerifier(..., previous_secrets=...)` and multi-`v1` header parsing for HMAC key rotation (HG-209).\n\n"
        "### Fixed\n"
        "- Reject far-future timestamps exceeding `tolerance` in `WebhookVerifier.verify`.\n",
    )
)
PYEOF
