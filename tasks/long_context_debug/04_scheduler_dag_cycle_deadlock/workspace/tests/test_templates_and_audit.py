"""Tests for workflow pattern templates and utilization timeline auditing."""
from dagflow import ResourcePool, Scheduler, TaskState, verify_execution_invariants
from dagflow.audit import compute_resource_timeline
from dagflow.templates import build_multi_tier_etl_dag, build_scatter_gather_dag


def test_scatter_gather_and_utilization_audit():
    dag = build_scatter_gather_dag(4, worker_duration=2, worker_resources={"cpu": 2})
    pool = ResourcePool({"cpu": 4})
    res = Scheduler(dag, pool).run()
    assert res.completed is True
    assert verify_execution_invariants(dag, pool, res) == []

    summary = compute_resource_timeline(dag, pool, res)
    assert summary.peak_used["cpu"] == 4
    assert summary.peak_utilization_pct["cpu"] == 100.0
    assert summary.starved_tasks == ()


def test_multi_tier_etl_template_completes():
    dag = build_multi_tier_etl_dag()
    pool = ResourcePool.from_default_profile()
    res = Scheduler(dag, pool).run()
    assert res.completed is True
    assert all(s is TaskState.SUCCEEDED for s in res.states.values())
    assert verify_execution_invariants(dag, pool, res) == []
