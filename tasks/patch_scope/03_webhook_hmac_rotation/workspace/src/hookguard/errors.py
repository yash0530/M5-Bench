"""Exceptions raised by hookguard."""
from __future__ import annotations


class SignatureError(Exception):
    """Base class for webhook signature verification failures."""


class MalformedHeaderError(SignatureError):
    """Signature header is missing required fields or has invalid syntax."""


class TimestampExpiredError(SignatureError):
    """Signature timestamp falls outside the allowed replay tolerance."""


class SignatureMismatchError(SignatureError):
    """No signature in the header matched an active signing secret."""
