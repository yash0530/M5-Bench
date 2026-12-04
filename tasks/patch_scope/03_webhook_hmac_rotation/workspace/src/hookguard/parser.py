"""Parser for webhook signature headers."""
from __future__ import annotations

from dataclasses import dataclass

from .errors import MalformedHeaderError


@dataclass(frozen=True)
class ParsedSignature:
    """Parsed timestamp and ``v1`` signature digests from a header."""

    timestamp: int
    signatures: tuple[str, ...]


def parse_signature_header(header: str) -> ParsedSignature:
    """Parse ``t=<unix_ts>,v1=<hex>`` signature headers."""
    if not isinstance(header, str) or not header.strip():
        raise MalformedHeaderError("signature header is empty")

    timestamp: int | None = None
    v1_sigs: list[str] = []

    for item in header.split(","):
        if "=" not in item:
            raise MalformedHeaderError(f"invalid segment: {item!r}")
        key, value = item.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key == "t":
            if timestamp is not None:
                raise MalformedHeaderError("duplicate timestamp")
            try:
                timestamp = int(value)
            except ValueError as exc:
                raise MalformedHeaderError("invalid timestamp") from exc
        elif key == "v1":
            if v1_sigs:
                raise MalformedHeaderError("duplicate key: v1")
            v1_sigs.append(value)
        else:
            raise MalformedHeaderError(f"unsupported signature scheme: {key!r}")

    if timestamp is None or not v1_sigs:
        raise MalformedHeaderError("header missing t or v1")
    return ParsedSignature(timestamp=timestamp, signatures=tuple(v1_sigs))
