"""Cluster quota validation and DAG preflight feasibility checks."""
from __future__ import annotations

from dataclasses import dataclass

from .errors import DagFlowError
from .graph import WorkflowDAG
from .models import TriggerRule
from .resources import ResourcePool


@dataclass(frozen=True)
class PreflightReport:
    ok: bool
    task_count: int
    edge_count: int
    bottleneck_resources: tuple[str, ...]
    warnings: tuple[str, ...]
    errors: tuple[str, ...]


def preflight_check(dag: WorkflowDAG, pool: ResourcePool) -> PreflightReport:
    """Validate acyclicity, cluster capacity feasibility, and trigger configuration."""
    errors: list[str] = []
    warnings: list[str] = []

    try:
        dag.validate()
    except DagFlowError as exc:
        errors.append(str(exc))

    caps = pool.capacities()
    peak_ratio: dict[str, float] = {k: 0.0 for k in caps}

    for tid in dag.task_ids():
        spec = dag.task(tid)
        for rname, qty in spec.resources.items():
            if qty <= 0:
                continue
            cap = caps.get(rname, 0)
            if qty > cap:
                errors.append(f"task {tid!r} requests {rname}={qty} > cluster capacity {cap}")
            elif cap > 0:
                peak_ratio[rname] = max(peak_ratio[rname], qty / cap)

        ups = dag.upstream_ids(tid)
        if not ups and spec.trigger_rule is not TriggerRule.ALL_SUCCESS:
            warnings.append(f"root task {tid!r} uses non-default trigger {spec.trigger_rule.value}")

    bottlenecks = tuple(sorted(k for k, ratio in peak_ratio.items() if ratio >= 0.75))
    return PreflightReport(
        ok=len(errors) == 0,
        task_count=len(dag.task_ids()),
        edge_count=len(dag.edges()),
        bottleneck_resources=bottlenecks,
        warnings=tuple(warnings),
        errors=tuple(errors),
    )
