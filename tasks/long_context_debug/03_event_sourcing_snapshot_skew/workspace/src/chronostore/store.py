"""In-memory append-only event store with per-stream OCC and global feed."""
from __future__ import annotations

import copy
from typing import Iterable

from .errors import ConcurrencyConflictError
from .models import EventEnvelope, NewEvent


class InMemoryEventStore:
    """Append-only event log supporting optimistic concurrency and global catch-up."""

    def __init__(self) -> None:
        self._streams: dict[str, list[EventEnvelope]] = {}
        self._global_log: list[EventEnvelope] = []

    def stream_version(self, stream_id: str) -> int:
        return len(self._streams.get(stream_id, ()))

    def global_head(self) -> int:
        return len(self._global_log)

    def stream_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._streams))

    def append(
        self,
        stream_id: str,
        expected_version: int,
        events: Iterable[NewEvent],
    ) -> tuple[EventEnvelope, ...]:
        """Atomically append ``events`` if ``stream_version(stream_id) == expected_version``."""
        batch = list(events)
        current = self.stream_version(stream_id)
        if current != expected_version:
            raise ConcurrencyConflictError(
                f"stream {stream_id!r}: expected version {expected_version}, actual {current}"
            )
        if not batch:
            return ()

        stream = self._streams.setdefault(stream_id, [])
        committed: list[EventEnvelope] = []
        for idx, ev in enumerate(batch, start=1):
            env = EventEnvelope(
                stream_id=stream_id,
                stream_version=current + idx,
                global_pos=len(self._global_log) + 1,
                event_type=ev.event_type,
                schema_version=ev.schema_version,
                payload=copy.deepcopy(ev.payload),
                command_id=ev.command_id,
                metadata=ev.metadata,
            )
            stream.append(env)
            self._global_log.append(env)
            committed.append(env)
        return tuple(committed)

    def read_stream(self, stream_id: str, *, after_version: int = 0) -> list[EventEnvelope]:
        stream = self._streams.get(stream_id, [])
        if after_version <= 0:
            return list(stream)
        return [e for e in stream if e.stream_version > after_version]

    def read_global(self, *, after_pos: int = 0, limit: int | None = None) -> list[EventEnvelope]:
        if after_pos <= 0:
            sliced = self._global_log
        else:
            sliced = self._global_log[after_pos:]
        if limit is not None:
            return list(sliced[:limit])
        return list(sliced)
