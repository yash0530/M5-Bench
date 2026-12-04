"""Resource utilization timeline and starvation auditing."""
from __future__ import annotations

from dataclasses import dataclass

from .graph import WorkflowDAG
from .models import SchedulerResult, TaskState
from .resources import ResourcePool


@dataclass(frozen=True)
class UtilizationSummary:
    ticks_elapsed: int
    peak_used: dict[str, int]
    peak_utilization_pct: dict[str, float]
    max_queue_wait_ticks: int
    starved_tasks: tuple[str, ...]


def compute_resource_timeline(
    dag: WorkflowDAG,
    pool: ResourcePool,
    result: SchedulerResult,
    *,
    starvation_threshold_ticks: int = 20,
) -> UtilizationSummary:
    """Reconstruct per-tick peak resource utilization and queue wait extremes."""
    caps = pool.capacities()
    used = {k: 0 for k in caps}
    peak = {k: 0 for k in caps}

    for ev in result.trace:
        if ev.new_state is TaskState.RUNNING and ev.old_state is not TaskState.RUNNING:
            for k, qty in dag.task(ev.task_id).resources.items():
                used[k] = used.get(k, 0) + qty
                peak[k] = max(peak.get(k, 0), used[k])
        elif ev.old_state is TaskState.RUNNING and ev.new_state is not TaskState.RUNNING:
            for k, qty in dag.task(ev.task_id).resources.items():
                used[k] = max(0, used.get(k, 0) - qty)

    pct = {
        k: (100.0 * peak[k] / caps[k]) if caps[k] > 0 else 0.0
        for k in sorted(caps)
    }

    max_wait = 0
    starved: list[str] = []
    for tid in sorted(result.runtimes):
        rt = result.runtimes[tid]
        if rt.ready_since_tick is not None and rt.start_tick is not None:
            wait = max(0, rt.start_tick - rt.ready_since_tick)
            max_wait = max(max_wait, wait)
            if wait > starvation_threshold_ticks:
                starved.append(tid)

    return UtilizationSummary(
        ticks_elapsed=result.ticks_elapsed,
        peak_used=dict(sorted(peak.items())),
        peak_utilization_pct=pct,
        max_queue_wait_ticks=max_wait,
        starved_tasks=tuple(starved),
    )
