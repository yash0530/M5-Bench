"""Tests for multi-DAG batch execution and summary reporting."""
from dagflow import build_diamond_dag
from dagflow.batch_runner import execute_workflow_batch
from dagflow.templates import build_multi_tier_etl_dag, build_scatter_gather_dag


def test_batch_runner_executes_multiple_dags():
    batch = {
        "wf_diamond": build_diamond_dag(),
        "wf_scatter": build_scatter_gather_dag(3),
        "wf_etl": build_multi_tier_etl_dag(),
    }
    summary = execute_workflow_batch(batch)
    assert summary.all_completed is True
    assert summary.all_invariants_clean is True
    assert len(summary.records) == 3
    assert summary.total_makespan_ticks > 0
