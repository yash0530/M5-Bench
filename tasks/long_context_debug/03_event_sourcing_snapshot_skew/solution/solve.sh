#!/usr/bin/env bash
# Oracle fix for ChronoStore #405:
# 1. upcaster.py: chain multi-hop migrations and deep-copy payload so store envelopes stay immutable
# 2. repository.py: check snap.schema_version == AccountAggregate.SCHEMA_VERSION, upcast tail events, preserve recent_command_ids
# 3. projector.py: upcast global events before applying and advance last_global_pos to batch[-1].global_pos
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path


def sub(path: str, old: str, new: str) -> None:
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    assert text.count(old) == 1, (path, old)
    p.write_text(text.replace(old, new), encoding="utf-8")


sub(
    "src/chronostore/upcaster.py",
    '''from dataclasses import replace''',
    '''import copy
from dataclasses import replace''',
)

sub(
    "src/chronostore/upcaster.py",
    '''    def upcast(self, envelope: EventEnvelope) -> EventEnvelope:
        """Upgrade ``envelope`` to the latest registered schema version."""
        key = (envelope.event_type, envelope.schema_version)
        if key not in self._steps:
            return envelope
        # BUG: Applies only a single hop instead of looping multi-hop (e.g., v1 -> v2 -> v3),
        # and passes the stored payload dict directly so handlers that mutate in-place
        # corrupt the original EventEnvelope inside the store!
        to_ver, fn = self._steps[key]
        new_payload = fn(envelope.payload)
        return replace(envelope, schema_version=to_ver, payload=new_payload)''',
    '''    def upcast(self, envelope: EventEnvelope) -> EventEnvelope:
        """Upgrade ``envelope`` to the latest registered schema version without mutating input."""
        cur_ver = envelope.schema_version
        cur_payload = copy.deepcopy(envelope.payload)
        while (envelope.event_type, cur_ver) in self._steps:
            to_ver, fn = self._steps[(envelope.event_type, cur_ver)]
            cur_payload = fn(copy.deepcopy(cur_payload))
            cur_ver = to_ver
        if cur_ver == envelope.schema_version:
            return envelope
        return replace(envelope, schema_version=cur_ver, payload=cur_payload)''',
)

sub(
    "src/chronostore/repository.py",
    '''        snap = self.snapshots.load(stream_id)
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
            return agg''',
    '''        snap = self.snapshots.load(stream_id)
        if snap is not None and snap.schema_version == AccountAggregate.SCHEMA_VERSION:
            agg = AccountAggregate.from_state_dict(
                stream_id=stream_id,
                version=snap.aggregate_version,
                state=snap.state,
                recent_command_ids=snap.recent_command_ids,
            )
            tail = self.store.read_stream(stream_id, after_version=snap.aggregate_version)
            for env in tail:
                agg.apply(self.upcaster.upcast(env))
            return agg''',
)

sub(
    "src/chronostore/repository.py",
    '''    def save_snapshot(self, agg: AccountAggregate) -> None:
        # BUG 3: Drops recent_command_ids (saves empty tuple) so command retries
        # after snapshotting lose idempotency protection!
        self.snapshots.save(
            stream_id=agg.stream_id,
            aggregate_version=agg.version,
            schema_version=AccountAggregate.SCHEMA_VERSION,
            state=agg.to_state_dict(),
            recent_command_ids=(),
        )''',
    '''    def save_snapshot(self, agg: AccountAggregate) -> None:
        self.snapshots.save(
            stream_id=agg.stream_id,
            aggregate_version=agg.version,
            schema_version=AccountAggregate.SCHEMA_VERSION,
            state=agg.to_state_dict(),
            recent_command_ids=tuple(agg.recent_command_ids),
        )''',
)

sub(
    "src/chronostore/projector.py",
    '''            for raw_env in batch:
                # BUG 1: Does not upcast raw_env via self.upcaster before applying!
                if self.projection.handles(raw_env.event_type):
                    self.projection.apply(raw_env)
                    handled_in_batch += 1
                    total_handled += 1
            # BUG 2: Advances last_global_pos by handled_in_batch instead of batch[-1].global_pos,
            # causing re-projection of prior events whenever unhandled events exist in batch!
            self.checkpoint.last_global_pos += handled_in_batch''',
    '''            for raw_env in batch:
                env = self.upcaster.upcast(raw_env)
                if self.projection.handles(env.event_type):
                    self.projection.apply(env)
                    handled_in_batch += 1
                    total_handled += 1
            self.checkpoint.last_global_pos = batch[-1].global_pos''',
)
PYEOF

cat > tests/test_upcast_snapshot_projection_regression.py <<'PYEOF'
"""Regression tests for ChronoStore #405: multi-hop upcasting, stale snapshots, dedup, and watermarks."""
import copy

from chronostore import (
    AccountRepository,
    BalanceSummaryProjection,
    Command,
    InMemoryEventStore,
    InMemorySnapshotStore,
    NewEvent,
    ProjectionEngine,
    default_upcaster_chain,
)


def test_multihop_upcast_and_stale_snapshot_fallback():
    store = InMemoryEventStore()
    snaps = InMemorySnapshotStore()
    store.append(
        "acc-1",
        0,
        [
            NewEvent("AccountOpened", 1, {"initial_balance": 1000}, command_id="c1"),
            NewEvent("FundsDeposited", 1, {"amount": 500}, command_id="c2"),
            NewEvent("AuditNoteAdded", 1, {"note": "audit"}, command_id="c3"),
        ],
    )
    orig_payload = copy.deepcopy(store.read_stream("acc-1")[0].payload)
    up = default_upcaster_chain().upcast(store.read_stream("acc-1")[0])
    assert up.schema_version == 3
    assert store.read_stream("acc-1")[0].payload == orig_payload

    snaps.save(
        stream_id="acc-1",
        aggregate_version=1,
        schema_version=1,
        state={"available_cents": 1000, "currency": "USD"},
    )
    repo = AccountRepository(store, snaps, snapshot_interval=2)
    agg = repo.load("acc-1")
    assert agg.available_cents == 1500
    assert agg.tier == "STANDARD"


def test_snapshot_preserves_dedup_and_projection_handles_gaps():
    store = InMemoryEventStore()
    snaps = InMemorySnapshotStore()
    repo = AccountRepository(store, snaps, snapshot_interval=2)

    repo.execute(Command("k1", "acc-2", "OPEN", {"opening_cents": 1000}))
    repo.execute(Command("k2", "acc-2", "DEPOSIT", {"amount_cents": 400}))
    repo.execute(Command("k3", "acc-2", "NOTE", {"note": "gap"}))
    res = repo.execute(Command("k2", "acc-2", "DEPOSIT", {"amount_cents": 400}))
    assert res.deduplicated is True

    proj = BalanceSummaryProjection()
    eng = ProjectionEngine(store, proj)
    eng.catch_up(batch_size=2)
    assert eng.checkpoint.last_global_pos == 3
    assert eng.catch_up(batch_size=2) == 0
    assert proj.views["acc-2"].available_cents == 1400
PYEOF
