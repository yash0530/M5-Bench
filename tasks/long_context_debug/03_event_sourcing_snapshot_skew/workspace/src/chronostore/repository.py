"""Aggregate repository combining event store, upcaster, and snapshots."""
from __future__ import annotations

from .aggregate import AccountAggregate
from .models import Command, CommandResult
from .snapshot_store import InMemorySnapshotStore
from .store import InMemoryEventStore
from .upcaster import UpcasterChain, default_upcaster_chain


class AccountRepository:
    """Loads, executes commands on, and snapshots AccountAggregate instances."""

    def __init__(
        self,
        store: InMemoryEventStore,
        snapshots: InMemorySnapshotStore | None = None,
        upcaster: UpcasterChain | None = None,
        *,
        snapshot_interval: int = 10,
    ) -> None:
        self.store = store
        self.snapshots = snapshots if snapshots is not None else InMemorySnapshotStore()
        self.upcaster = upcaster if upcaster is not None else default_upcaster_chain()
        self.snapshot_interval = max(1, snapshot_interval)

    def load(self, stream_id: str) -> AccountAggregate:
        """Hydrate ``AccountAggregate`` from snapshot (if compatible) + upcasted tail events."""
        snap = self.snapshots.load(stream_id)
        if snap is not None:
            # BUG 1: Does not check snap.schema_version == AccountAggregate.SCHEMA_VERSION!
            # BUG 2: Tail events replayed after snapshot are NOT passed through self.upcaster!
            agg = AccountAggregate.from_state_dict(
                stream_id=stream_id,
                version=snap.aggregate_version,
                state=snap.state,
                recent_command_ids=snap.recent_command_ids,
            )
            tail = self.store.read_stream(stream_id, after_version=snap.aggregate_version)
            for env in tail:
                agg.apply(env)
            return agg

        agg = AccountAggregate(stream_id=stream_id)
        for env in self.store.read_stream(stream_id, after_version=0):
            agg.apply(self.upcaster.upcast(env))
        return agg

    def save_snapshot(self, agg: AccountAggregate) -> None:
        # BUG 3: Drops recent_command_ids (saves empty tuple) so command retries
        # after snapshotting lose idempotency protection!
        self.snapshots.save(
            stream_id=agg.stream_id,
            aggregate_version=agg.version,
            schema_version=AccountAggregate.SCHEMA_VERSION,
            state=agg.to_state_dict(),
            recent_command_ids=(),
        )

    def execute(self, cmd: Command, *, force_snapshot: bool = False) -> CommandResult:
        """Execute ``cmd`` idempotently with OCC and optional auto-snapshotting."""
        agg = self.load(cmd.stream_id)
        if agg.has_processed(cmd.command_id):
            return CommandResult(
                stream_id=cmd.stream_id,
                new_version=agg.version,
                deduplicated=True,
                emitted_events=(),
            )

        expected_version = agg.version
        new_events = agg.decide(cmd)
        committed = self.store.append(cmd.stream_id, expected_version, new_events)
        for env in committed:
            agg.apply(self.upcaster.upcast(env))

        if force_snapshot or (agg.version > 0 and agg.version % self.snapshot_interval == 0):
            self.save_snapshot(agg)

        return CommandResult(
            stream_id=cmd.stream_id,
            new_version=agg.version,
            deduplicated=False,
            emitted_events=committed,
        )
