"""Workflow simulation helpers and deterministic failure-injection runners."""
from __future__ import annotations

from typing import Mapping

from .graph import WorkflowDAG
from .models import EdgeKind, SchedulerConfig, SchedulerResult, TaskSpec, TriggerRule
from .resources import ResourcePool
from .scheduler import Scheduler, TaskExecutor


def build_diamond_dag(
    *,
    root_res: dict[str, int] | None = None,
    left_res: dict[str, int] | None = None,
    right_res: dict[str, int] | None = None,
    join_res: dict[str, int] | None = None,
    join_rule: TriggerRule = TriggerRule.ALL_SUCCESS,
) -> WorkflowDAG:
    dag = WorkflowDAG()
    dag.add_task(TaskSpec("root", duration_ticks=1, priority=10, resources=root_res or {"cpu": 1}))
    dag.add_task(TaskSpec("left", duration_ticks=2, priority=5, resources=left_res or {"cpu": 1}))
    dag.add_task(TaskSpec("right", duration_ticks=1, priority=5, resources=right_res or {"cpu": 1}))
    dag.add_task(TaskSpec("join", duration_ticks=1, priority=8, resources=join_res or {"cpu": 1}, trigger_rule=join_rule))
    dag.add_edge("root", "left", EdgeKind.DATA)
    dag.add_edge("root", "right", EdgeKind.DATA)
    dag.add_edge("left", "join", EdgeKind.DATA)
    dag.add_edge("right", "join", EdgeKind.DATA)
    return dag


def make_attempt_executor(fail_attempts: Mapping[str, set[int]]) -> TaskExecutor:
    """Return an executor that fails ``task_id`` whenever ``attempt in fail_attempts[task_id]``."""
    def _exec(task_id: str, attempt: int) -> bool:
        return attempt not in fail_attempts.get(task_id, set())

    return _exec


def run_workflow(
    dag: WorkflowDAG,
    capacities: dict[str, int] | None = None,
    *,
    fail_attempts: Mapping[str, set[int]] | None = None,
    config: SchedulerConfig | None = None,
) -> SchedulerResult:
    pool = ResourcePool(capacities) if capacities is not None else ResourcePool.from_default_profile()
    sched = Scheduler(dag, pool, config=config)
    return sched.run(make_attempt_executor(fail_attempts or {}))
