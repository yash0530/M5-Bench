"""Exception hierarchy for relay."""
from __future__ import annotations


class RelayError(Exception):
    """Base class for every error raised by relay."""


class TransientError(RelayError):
    """A failure that may succeed when retried (timeouts, 429/503, ...).

    ``retry_after`` carries a server-provided hint in seconds (e.g. the
    ``Retry-After`` header); the retry loop never waits *less* than it.
    """

    def __init__(self, message: str = "", *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class PermanentError(RelayError):
    """A failure that will not succeed on retry (4xx, validation, auth)."""
