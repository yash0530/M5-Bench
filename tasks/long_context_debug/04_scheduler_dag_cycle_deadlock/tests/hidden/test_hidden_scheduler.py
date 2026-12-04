"""Hidden ground-truth tests for DagFlow #512 (never shipped to agent)."""
import json
from pathlib import Path

import pytest

from dagflow import (
    CycleDetectedError,
    EdgeKind,
    ResourcePool,
    Scheduler,
    TaskSpec,
    TaskState,
    TriggerDecision,
    TriggerRule,
    WorkflowDAG,
    evaluate_trigger,
    make_attempt_executor,
    run_workflow,
    verify_execution_invariants,
)
from dagflow.loader import dag_from_json
from dagflow.planner import estimate_schedule_bounds


def test_control_and_fallback_cycles_rejected_atomically():
    dag = WorkflowDAG()
    dag.add_task(TaskSpec("a"))
    dag.add_task(TaskSpec("b"))
    dag.add_task(TaskSpec("c"))
    dag.add_edge("a", "b", EdgeKind.DATA)
    dag.add_edge("b", "c", EdgeKind.CONTROL)

    with pytest.raises(CycleDetectedError):
        dag.add_edge("c", "a", EdgeKind.FALLBACK)

    # Atomic rejection: c->a must NOT have been added
    assert not dag.has_cycle()
    assert dag.topological_order() == ["a", "b", "c"]


def test_trigger_rules_on_failure_skip_and_cancel():
    assert evaluate_trigger(TriggerRule.ALL_SUCCESS, [TaskState.SUCCEEDED, TaskState.FAILED]) is TriggerDecision.UPSTREAM_FAIL
    assert evaluate_trigger(TriggerRule.ALL_SUCCESS, [TaskState.SUCCEEDED, TaskState.SKIPPED]) is TriggerDecision.UPSTREAM_FAIL
    assert evaluate_trigger(TriggerRule.ALL_SUCCESS, [TaskState.CANCELLED]) is TriggerDecision.UPSTREAM_FAIL
    assert evaluate_trigger(TriggerRule.NONE_FAILED, [TaskState.SUCCEEDED, TaskState.FAILED]) is TriggerDecision.UPSTREAM_FAIL
    assert evaluate_trigger(TriggerRule.ONE_SUCCESS, [TaskState.FAILED, TaskState.CANCELLED]) is TriggerDecision.UPSTREAM_FAIL
    assert evaluate_trigger(TriggerRule.ALL_DONE, [TaskState.FAILED, TaskState.CANCELLED]) is TriggerDecision.RUN


def test_upstream_failure_cascades_and_runs_all_done_cleanup():
    raw = Path(__file__).resolve().parents[1] / "specs" / "sample_pipelines.json"
    doc = json.loads(raw.read_text(encoding="utf-8"))
    dag = dag_from_json(json.dumps(doc["pipelines"]["ml_training_with_cleanup"]))
    pool = ResourcePool.from_default_profile()

    # Check bounds work on mixed DATA/CONTROL/FALLBACK DAG
    est = estimate_schedule_bounds(dag, pool)
    assert est.critical_path_ticks == 10

    # train_gpu fails on both attempt 1 and attempt 2 -> FAILED
    res = run_workflow(dag, fail_attempts={"train_gpu": {1, 2}})
    assert res.completed is True
    assert not res.deadlocked
    assert res.states["fetch_data"] is TaskState.SUCCEEDED
    assert res.states["validate_schema"] is TaskState.SUCCEEDED
    assert res.states["train_gpu"] is TaskState.FAILED
    assert res.states["eval_model"] is TaskState.UPSTREAM_FAILED
    assert res.states["cleanup_scratch"] is TaskState.SUCCEEDED
    assert verify_execution_invariants(dag, pool, res) == []


def test_retry_and_cancellation_release_resources_without_deadlock():
    # Tight capacity: gpu=2 total. Task 'flaky' needs gpu=2 and fails on attempt 1.
    dag = WorkflowDAG()
    dag.add_task(TaskSpec("flaky", duration_ticks=1, priority=10, max_retries=1, retry_backoff_ticks=1, resources={"gpu": 2}))
    dag.add_task(TaskSpec("after", duration_ticks=1, priority=5, resources={"gpu": 2}))
    dag.add_edge("flaky", "after", EdgeKind.DATA)

    pool = ResourcePool({"gpu": 2})
    res = Scheduler(dag, pool).run(make_attempt_executor({"flaky": {1}}))
    assert res.completed is True
    assert res.states["flaky"] is TaskState.SUCCEEDED
    assert res.states["after"] is TaskState.SUCCEEDED
    assert res.runtimes["flaky"].attempts == 2
    assert verify_execution_invariants(dag, pool, res) == []

    # Now test mid-flight cancel_task releasing resources and cascading downstream
    dag2 = WorkflowDAG()
    dag2.add_task(TaskSpec("victim", duration_ticks=5, priority=10, resources={"gpu": 2}))
    dag2.add_task(TaskSpec("victim_child", duration_ticks=1, priority=8, resources={"gpu": 1}))
    dag2.add_task(TaskSpec("peer", duration_ticks=1, priority=1, resources={"gpu": 2}))
    dag2.add_task(TaskSpec("cleanup", duration_ticks=1, priority=1, resources={"gpu": 1}, trigger_rule=TriggerRule.ALL_DONE))
    dag2.add_edge("victim", "victim_child", EdgeKind.DATA)
    dag2.add_edge("victim_child", "cleanup", EdgeKind.FALLBACK)

    pool2 = ResourcePool({"gpu": 2})
    sched2 = Scheduler(dag2, pool2)

    def hook(tick: int, s: Scheduler) -> None:
        if tick == 1:
            s.cancel_task("victim", "user_abort")

    res2 = sched2.run(on_tick=hook)
    assert res2.completed is True
    assert res2.states["victim"] is TaskState.CANCELLED
    assert res2.states["victim_child"] is TaskState.UPSTREAM_FAILED
    assert res2.states["peer"] is TaskState.SUCCEEDED
    assert res2.states["cleanup"] is TaskState.SUCCEEDED
    assert res2.runtimes["peer"].start_tick == 1
    assert verify_execution_invariants(dag2, pool2, res2) == []


def test_work_conserving_dispatch_avoids_head_of_line_blocking():
    # Capacity: gpu=2, cpu=4.
    # holder starts at tick 0 (priority=20, gpu=1, duration=3) -> leaves gpu=1, cpu=4.
    # big_gpu is READY at tick 0 (priority=10, gpu=2) -> cannot fit!
    # small_cpu is READY at tick 0 (priority=1, cpu=1, duration=2) -> MUST run at tick 0!
    dag = WorkflowDAG()
    dag.add_task(TaskSpec("holder", duration_ticks=3, priority=20, resources={"gpu": 1}))
    dag.add_task(TaskSpec("big_gpu", duration_ticks=2, priority=10, resources={"gpu": 2}))
    dag.add_task(TaskSpec("small_cpu", duration_ticks=2, priority=1, resources={"cpu": 1}))

    pool = ResourcePool({"gpu": 2, "cpu": 4})
    res = Scheduler(dag, pool).run()
    assert res.completed is True
    assert res.runtimes["holder"].start_tick == 0
    assert res.runtimes["small_cpu"].start_tick == 0
    assert res.runtimes["big_gpu"].start_tick == 3
    assert res.ticks_elapsed == 5
    assert verify_execution_invariants(dag, pool, res) == []
