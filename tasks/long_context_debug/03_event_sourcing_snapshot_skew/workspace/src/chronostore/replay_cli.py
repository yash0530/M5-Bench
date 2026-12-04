"""Offline fixture import/export and migration audit helpers."""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .audit_log import verify_store_integrity
from .compactor import verify_snapshot_equivalence
from .models import NewEvent
from .snapshot_store import InMemorySnapshotStore
from .store import InMemoryEventStore
from .upcaster import UpcasterChain, default_upcaster_chain


def load_fixture_into_store(
    fixture_path: Path | str,
    store: InMemoryEventStore | None = None,
) -> InMemoryEventStore:
    """Load a JSON stream fixture (including historical schema versions) into an event store."""
    st = store if store is not None else InMemoryEventStore()
    doc = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
    for stream_obj in doc.get("streams", []):
        sid = str(stream_obj["stream_id"])
        batch = [
            NewEvent(
                event_type=str(ev["event_type"]),
                schema_version=int(ev["schema_version"]),
                payload=dict(ev["payload"]),
                command_id=str(ev.get("command_id", "")),
            )
            for ev in stream_obj.get("events", [])
        ]
        st.append(sid, st.stream_version(sid), batch)
    return st


def export_store_json(store: InMemoryEventStore) -> str:
    """Serialize all streams in ``store`` to deterministic JSON."""
    streams_out: list[dict[str, Any]] = []
    for sid in store.stream_ids():
        evs = [
            {
                "stream_version": e.stream_version,
                "global_pos": e.global_pos,
                "event_type": e.event_type,
                "schema_version": e.schema_version,
                "payload": e.payload,
                "command_id": e.command_id,
            }
            for e in store.read_stream(sid, after_version=0)
        ]
        streams_out.append({"stream_id": sid, "events": evs})
    return json.dumps({"streams": streams_out}, sort_keys=True, indent=2)


def run_migration_audit(
    store: InMemoryEventStore,
    snapshots: InMemorySnapshotStore,
    upcaster: UpcasterChain | None = None,
) -> dict[str, Any]:
    """Run store contiguity and snapshot-vs-replay checks."""
    chain = upcaster if upcaster is not None else default_upcaster_chain()
    integrity = verify_store_integrity(store)
    mismatches = verify_snapshot_equivalence(store, snapshots, chain)
    return {
        "integrity": asdict(integrity),
        "snapshot_mismatches": [asdict(m) for m in mismatches],
        "ok": integrity.contiguous_global and integrity.contiguous_streams and not mismatches,
    }
