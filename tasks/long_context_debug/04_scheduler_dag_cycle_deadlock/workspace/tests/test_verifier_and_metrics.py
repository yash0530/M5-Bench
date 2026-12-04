"""Tests for trace invariant verifier and metrics reporting."""
from dagflow import EdgeKind, ResourcePool, Scheduler, TaskSpec, WorkflowDAG, compute_run_metrics, verify_execution_invariants


def test_verifier_and_metrics_on_multi_resource_pipeline():
    dag = WorkflowDAG()
    dag.add_task(TaskSpec("ingest", duration_ticks=2, priority=5, resources={"cpu": 2, "io_slot": 1}))
    dag.add_task(TaskSpec("prep_a", duration_ticks=2, priority=4, resources={"cpu": 2, "mem_gb": 4}))
    dag.add_task(TaskSpec("prep_b", duration_ticks=3, priority=4, resources={"cpu": 2, "mem_gb": 4}))
    dag.add_task(TaskSpec("train", duration_ticks=2, priority=9, resources={"cpu": 4, "gpu": 2}))
    dag.add_edge("ingest", "prep_a", EdgeKind.DATA)
    dag.add_edge("ingest", "prep_b", EdgeKind.DATA)
    dag.add_edge("prep_a", "train", EdgeKind.DATA)
    dag.add_edge("prep_b", "train", EdgeKind.DATA)

    pool = ResourcePool.from_default_profile()
    res = Scheduler(dag, pool).run()
    assert res.completed
    assert verify_execution_invariants(dag, pool, res) == []
    m = compute_run_metrics(res)
    assert m.succeeded_count == 4
    assert m.failed_count == 0
    assert m.makespan_ticks == 7
