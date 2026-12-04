"""Scheduler checkpoint serialization and deterministic state restoration."""
from __future__ import annotations

import json
from typing import Any

from .graph import WorkflowDAG
from .models import SchedulerConfig, TaskRuntime, TaskState
from .resources import ResourcePool
from .scheduler import Scheduler


def export_scheduler_checkpoint(scheduler: Scheduler) -> str:
    """Serialize active Scheduler tick, runtimes, and pool leases to JSON."""
    runtimes_payload: dict[str, Any] = {}
    for tid in sorted(scheduler.runtimes):
        rt = scheduler.runtimes[tid]
        runtimes_payload[tid] = {
            "state": rt.state.value,
            "attempts": rt.attempts,
            "remaining_ticks": rt.remaining_ticks,
            "ready_since_tick": rt.ready_since_tick,
            "retry_ready_tick": rt.retry_ready_tick,
            "start_tick": rt.start_tick,
            "finish_tick": rt.finish_tick,
        }
    leases = {tid: scheduler.pool.held_by(tid) for tid in sorted(scheduler.runtimes) if scheduler.pool.held_by(tid)}
    return json.dumps(
        {
            "tick": scheduler.tick,
            "capacities": scheduler.pool.capacities(),
            "leases": leases,
            "runtimes": runtimes_payload,
        },
        sort_keys=True,
        indent=2,
    )


def restore_scheduler_checkpoint(
    raw_json: str,
    dag: WorkflowDAG,
    config: SchedulerConfig | None = None,
) -> Scheduler:
    """Restore a ``Scheduler`` instance from a serialized checkpoint JSON."""
    doc = json.loads(raw_json)
    pool = ResourcePool({str(k): int(v) for k, v in doc["capacities"].items()})
    sched = Scheduler(dag, pool, config=config)
    sched.tick = int(doc["tick"])
    sched.trace.clear()

    for tid, rt_doc in doc["runtimes"].items():
        spec = dag.task(tid)
        sched.runtimes[tid] = TaskRuntime(
            spec=spec,
            state=TaskState(rt_doc["state"]),
            attempts=int(rt_doc["attempts"]),
            remaining_ticks=int(rt_doc["remaining_ticks"]),
            ready_since_tick=rt_doc["ready_since_tick"],
            retry_ready_tick=rt_doc["retry_ready_tick"],
            start_tick=rt_doc["start_tick"],
            finish_tick=rt_doc["finish_tick"],
        )

    for tid, lease in doc.get("leases", {}).items():
        if lease:
            ok = pool.acquire(tid, {str(k): int(v) for k, v in lease.items()})
            if not ok:
                raise ValueError(f"failed to restore lease for task {tid!r}")
    return sched
