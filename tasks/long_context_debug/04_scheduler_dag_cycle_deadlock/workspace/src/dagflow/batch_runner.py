"""Multi-DAG batch orchestration and aggregate summary reporting."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .audit import UtilizationSummary, compute_resource_timeline
from .graph import WorkflowDAG
from .metrics import RunMetrics, compute_run_metrics
from .models import SchedulerConfig, SchedulerResult
from .quota import PreflightReport, preflight_check
from .resources import ResourcePool
from .scheduler import Scheduler
from .simulator import make_attempt_executor
from .verifier import verify_execution_invariants


@dataclass(frozen=True)
class WorkflowRunRecord:
    workflow_id: str
    preflight: PreflightReport
    result: SchedulerResult
    metrics: RunMetrics
    utilization: UtilizationSummary
    invariant_issues: tuple[str, ...]


@dataclass(frozen=True)
class BatchRunSummary:
    records: tuple[WorkflowRunRecord, ...]
    all_completed: bool
    all_invariants_clean: bool
    total_makespan_ticks: int


def execute_workflow_batch(
    workflows: Mapping[str, WorkflowDAG],
    capacities: dict[str, int] | None = None,
    *,
    fail_attempts_by_workflow: Mapping[str, Mapping[str, set[int]]] | None = None,
    config: SchedulerConfig | None = None,
) -> BatchRunSummary:
    """Validate and execute each named DAG sequentially against a fresh ResourcePool."""
    records: list[WorkflowRunRecord] = []
    fails_map = fail_attempts_by_workflow or {}

    for wf_id in sorted(workflows):
        dag = workflows[wf_id]
        pool = ResourcePool(capacities) if capacities is not None else ResourcePool.from_default_profile()
        pre = preflight_check(dag, pool)
        sched = Scheduler(dag, pool, config=config)
        res = sched.run(make_attempt_executor(fails_map.get(wf_id, {})))
        issues = tuple(verify_execution_invariants(dag, pool, res))
        records.append(
            WorkflowRunRecord(
                workflow_id=wf_id,
                preflight=pre,
                result=res,
                metrics=compute_run_metrics(res),
                utilization=compute_resource_timeline(dag, pool, res),
                invariant_issues=issues,
            )
        )

    return BatchRunSummary(
        records=tuple(records),
        all_completed=all(r.result.completed for r in records),
        all_invariants_clean=all(not r.invariant_issues for r in records),
        total_makespan_ticks=sum(r.metrics.makespan_ticks for r in records),
    )
