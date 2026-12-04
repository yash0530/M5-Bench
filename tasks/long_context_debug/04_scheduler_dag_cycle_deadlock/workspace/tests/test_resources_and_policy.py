"""Tests for ResourcePool atomicity, priority aging, and retry backoff."""
import pytest

from dagflow import (
    ResourceCapacityError,
    ResourcePool,
    TaskRuntime,
    TaskSpec,
    TaskState,
    TriggerDecision,
    TriggerRule,
    compute_retry_delay,
    effective_priority,
    evaluate_trigger,
)


def test_resource_pool_atomic_acquire_and_release():
    pool = ResourcePool({"cpu": 4, "gpu": 1})
    assert pool.acquire("t1", {"cpu": 2, "gpu": 1}) is True
    assert pool.available() == {"cpu": 2, "gpu": 0}

    # t2 needs cpu=2 and gpu=1 -> gpu insufficient -> MUST NOT subtract cpu!
    assert pool.acquire("t2", {"cpu": 2, "gpu": 1}) is False
    assert pool.available() == {"cpu": 2, "gpu": 0}
    assert pool.held_by("t2") == {}

    pool.release("t1")
    assert pool.available() == {"cpu": 4, "gpu": 1}

    with pytest.raises(ResourceCapacityError):
        pool.acquire("too-big", {"gpu": 2})


def test_priority_aging_and_retry_backoff():
    rt = TaskRuntime(spec=TaskSpec("t", priority=5), state=TaskState.READY, ready_since_tick=2)
    assert effective_priority(rt, current_tick=6, aging_per_tick=0.5) == 7.0
    assert compute_retry_delay(2, 1) == 2
    assert compute_retry_delay(2, 2) == 4
    assert compute_retry_delay(2, 3) == 8


def test_trigger_happy_paths():
    assert evaluate_trigger(TriggerRule.ALL_SUCCESS, [TaskState.SUCCEEDED, TaskState.SUCCEEDED]) is TriggerDecision.RUN
    assert evaluate_trigger(TriggerRule.ALL_SUCCESS, [TaskState.SUCCEEDED, TaskState.RUNNING]) is TriggerDecision.WAIT
    assert evaluate_trigger(TriggerRule.ALL_DONE, [TaskState.SUCCEEDED, TaskState.FAILED]) is TriggerDecision.RUN
    assert evaluate_trigger(TriggerRule.ONE_SUCCESS, [TaskState.RUNNING, TaskState.SUCCEEDED]) is TriggerDecision.RUN
    assert evaluate_trigger(TriggerRule.NONE_FAILED, [TaskState.SUCCEEDED, TaskState.SKIPPED]) is TriggerDecision.RUN
