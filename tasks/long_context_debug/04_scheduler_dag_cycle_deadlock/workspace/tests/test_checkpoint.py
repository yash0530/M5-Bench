"""Tests for scheduler checkpoint export and restoration."""
from dagflow import EdgeKind, ResourcePool, Scheduler, TaskSpec, TaskState, WorkflowDAG
from dagflow.checkpoint import export_scheduler_checkpoint, restore_scheduler_checkpoint


def test_scheduler_checkpoint_roundtrip_completes_run():
    dag = WorkflowDAG()
    dag.add_task(TaskSpec("a", duration_ticks=3, priority=10, resources={"cpu": 2}))
    dag.add_task(TaskSpec("b", duration_ticks=2, priority=5, resources={"cpu": 2}))
    dag.add_edge("a", "b", EdgeKind.DATA)

    pool = ResourcePool({"cpu": 4})
    sched = Scheduler(dag, pool)

    saved: list[str] = []

    def hook(tick: int, s: Scheduler) -> None:
        if tick == 1:
            saved.append(export_scheduler_checkpoint(s))

    res1 = sched.run(on_tick=hook)
    assert res1.completed is True
    assert len(saved) == 1

    restored = restore_scheduler_checkpoint(saved[0], dag)
    assert restored.tick == 1
    assert restored.runtimes["a"].state is TaskState.RUNNING
    assert restored.pool.held_by("a") == {"cpu": 2}
    res2 = restored.run()
    assert res2.completed is True
    assert res2.states["b"] is TaskState.SUCCEEDED
    assert res2.ticks_elapsed == 5
