"""Tests for DATA-edge DAG construction, topological sort, and DATA cycle rejection."""
import pytest

from dagflow import CycleDetectedError, DuplicateTaskError, EdgeKind, TaskSpec, WorkflowDAG
from dagflow.loader import dag_from_json, dag_to_json, estimate_critical_path_ticks


def test_topological_order_and_critical_path():
    dag = WorkflowDAG()
    dag.add_task(TaskSpec("a", duration_ticks=2))
    dag.add_task(TaskSpec("b", duration_ticks=5))
    dag.add_task(TaskSpec("c", duration_ticks=1))
    dag.add_task(TaskSpec("d", duration_ticks=3))
    dag.add_edge("a", "b", EdgeKind.DATA)
    dag.add_edge("a", "c", EdgeKind.DATA)
    dag.add_edge("b", "d", EdgeKind.DATA)
    dag.add_edge("c", "d", EdgeKind.DATA)

    order = dag.topological_order()
    assert order[0] == "a"
    assert order[-1] == "d"
    assert estimate_critical_path_ticks(dag) == 10

    reloaded = dag_from_json(dag_to_json(dag))
    assert reloaded.topological_order() == order


def test_data_cycle_and_duplicate_rejected():
    dag = WorkflowDAG()
    dag.add_task(TaskSpec("x"))
    dag.add_task(TaskSpec("y"))
    with pytest.raises(DuplicateTaskError):
        dag.add_task(TaskSpec("x"))

    dag.add_edge("x", "y", EdgeKind.DATA)
    with pytest.raises(CycleDetectedError):
        dag.add_edge("y", "x", EdgeKind.DATA)
    with pytest.raises(CycleDetectedError):
        dag.add_edge("x", "x", EdgeKind.DATA)
