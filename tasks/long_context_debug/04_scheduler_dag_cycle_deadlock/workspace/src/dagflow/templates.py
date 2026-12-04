"""Reusable workflow DAG pattern builders."""
from __future__ import annotations

from .graph import WorkflowDAG
from .models import EdgeKind, TaskSpec, TriggerRule


def build_scatter_gather_dag(
    shards: int,
    *,
    worker_duration: int = 2,
    worker_resources: dict[str, int] | None = None,
    reducer_rule: TriggerRule = TriggerRule.ALL_SUCCESS,
) -> WorkflowDAG:
    """Build a fan-out / fan-in DAG with ``shards`` parallel workers."""
    if shards < 1:
        raise ValueError("shards must be >= 1")
    dag = WorkflowDAG()
    dag.add_task(TaskSpec("split", duration_ticks=1, priority=10, resources={"cpu": 1}))
    dag.add_task(
        TaskSpec(
            "gather",
            duration_ticks=1,
            priority=8,
            resources={"cpu": 1},
            trigger_rule=reducer_rule,
        )
    )
    wres = dict(worker_resources) if worker_resources is not None else {"cpu": 1}
    for i in range(shards):
        wid = f"worker_{i}"
        dag.add_task(TaskSpec(wid, duration_ticks=worker_duration, priority=5, resources=wres))
        dag.add_edge("split", wid, EdgeKind.DATA)
        dag.add_edge(wid, "gather", EdgeKind.DATA)
    return dag


def build_canary_rollout_dag() -> WorkflowDAG:
    """Build a canary deployment DAG with an ALL_DONE cleanup hook."""
    dag = WorkflowDAG()
    dag.add_task(TaskSpec("build", duration_ticks=1, priority=10, resources={"cpu": 2}))
    dag.add_task(TaskSpec("deploy_canary", duration_ticks=2, priority=8, resources={"cpu": 1}))
    dag.add_task(TaskSpec("verify_canary", duration_ticks=2, priority=8, resources={"cpu": 1}))
    dag.add_task(TaskSpec("promote_prod", duration_ticks=2, priority=7, resources={"cpu": 2}))
    dag.add_task(
        TaskSpec(
            "cleanup_canary",
            duration_ticks=1,
            priority=5,
            resources={"cpu": 1},
            trigger_rule=TriggerRule.ALL_DONE,
        )
    )
    dag.add_edge("build", "deploy_canary", EdgeKind.DATA)
    dag.add_edge("deploy_canary", "verify_canary", EdgeKind.DATA)
    dag.add_edge("verify_canary", "promote_prod", EdgeKind.DATA)
    dag.add_edge("verify_canary", "cleanup_canary", EdgeKind.FALLBACK)
    dag.add_edge("promote_prod", "cleanup_canary", EdgeKind.CONTROL)
    return dag


def build_multi_tier_etl_dag() -> WorkflowDAG:
    """Build a multi-tier ETL DAG with parallel ingest and shared aggregation."""
    dag = WorkflowDAG()
    for i in range(3):
        dag.add_task(TaskSpec(f"ingest_{i}", duration_ticks=1 + (i % 2), priority=10 - i, resources={"cpu": 2, "io_slot": 1}))
        dag.add_task(TaskSpec(f"clean_{i}", duration_ticks=2, priority=6, resources={"cpu": 2, "mem_gb": 4}))
        dag.add_edge(f"ingest_{i}", f"clean_{i}", EdgeKind.DATA)

    dag.add_task(TaskSpec("merge", duration_ticks=2, priority=9, resources={"cpu": 4, "mem_gb": 8}))
    dag.add_task(TaskSpec("publish", duration_ticks=1, priority=8, resources={"cpu": 1}))
    for i in range(3):
        dag.add_edge(f"clean_{i}", "merge", EdgeKind.DATA)
    dag.add_edge("merge", "publish", EdgeKind.DATA)
    return dag
