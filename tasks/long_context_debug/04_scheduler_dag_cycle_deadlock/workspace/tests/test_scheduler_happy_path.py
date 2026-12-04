"""Happy-path scheduler tests (all tasks succeed without failure or cancellation)."""
from dagflow import (
    EdgeKind,
    ResourcePool,
    Scheduler,
    TaskSpec,
    TaskState,
    WorkflowDAG,
    build_diamond_dag,
    compute_run_metrics,
    run_workflow,
    verify_execution_invariants,
)


def test_diamond_dag_completes_cleanly():
    dag = build_diamond_dag()
    pool = ResourcePool({"cpu": 4})
    sched = Scheduler(dag, pool)
    res = sched.run()
    assert res.completed is True
    assert not res.deadlocked
    assert all(s is TaskState.SUCCEEDED for s in res.states.values())
    assert verify_execution_invariants(dag, pool, res) == []
    metrics = compute_run_metrics(res)
    assert metrics.succeeded_count == 4
    assert metrics.makespan_ticks == 4


def test_serialized_cpu_contention_completes_in_priority_order():
    dag = WorkflowDAG()
    dag.add_task(TaskSpec("root", duration_ticks=1, priority=10, resources={"cpu": 2}))
    dag.add_task(TaskSpec("high", duration_ticks=2, priority=8, resources={"cpu": 2}))
    dag.add_task(TaskSpec("low", duration_ticks=2, priority=2, resources={"cpu": 2}))
    dag.add_edge("root", "high", EdgeKind.DATA)
    dag.add_edge("root", "low", EdgeKind.DATA)

    res = run_workflow(dag, capacities={"cpu": 2})
    assert res.completed is True
    assert res.runtimes["high"].start_tick == 1
    assert res.runtimes["low"].start_tick == 3
    assert res.ticks_elapsed == 5
