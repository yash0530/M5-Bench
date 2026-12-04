"""Static schedule lower-bound estimator and bottleneck analyzer."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .graph import WorkflowDAG
from .loader import estimate_critical_path_ticks
from .resources import ResourcePool


@dataclass(frozen=True)
class ScheduleEstimate:
    critical_path_ticks: int
    resource_work_bound_ticks: int
    lower_bound_makespan: int
    earliest_start: dict[str, int]
    earliest_finish: dict[str, int]
    most_contended_resource: str | None


def estimate_schedule_bounds(dag: WorkflowDAG, pool: ResourcePool) -> ScheduleEstimate:
    """Compute critical-path and work-bound makespan lower bounds for ``dag`` on ``pool``."""
    order = dag.topological_order()
    es: dict[str, int] = {}
    ef: dict[str, int] = {}
    work_totals: dict[str, int] = {}

    for tid in order:
        spec = dag.task(tid)
        ups = dag.upstream_ids(tid)
        start = max((ef[u] for u in ups), default=0)
        es[tid] = start
        ef[tid] = start + spec.duration_ticks
        for rname, qty in spec.resources.items():
            if qty > 0:
                work_totals[rname] = work_totals.get(rname, 0) + qty * spec.duration_ticks

    cp = estimate_critical_path_ticks(dag)
    caps = pool.capacities()
    work_bound = 0
    most_contended: str | None = None
    best_ratio = 0.0

    for rname, work in sorted(work_totals.items()):
        cap = caps.get(rname, 0)
        if cap > 0:
            bound = math.ceil(work / cap)
            work_bound = max(work_bound, bound)
            ratio = work / cap
            if ratio > best_ratio:
                best_ratio = ratio
                most_contended = rname

    return ScheduleEstimate(
        critical_path_ticks=cp,
        resource_work_bound_ticks=work_bound,
        lower_bound_makespan=max(cp, work_bound),
        earliest_start=es,
        earliest_finish=ef,
        most_contended_resource=most_contended,
    )
