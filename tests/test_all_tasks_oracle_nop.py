"""Full-suite sanity check: every task under tasks/ satisfies Oracle=1 & Nop=0."""
from __future__ import annotations

from pathlib import Path

import pytest

from m5bench.verifier import discover_tasks, run_oracle_and_nop

TASKS_ROOT = Path(__file__).resolve().parents[1] / "tasks"
ALL_TASKS = discover_tasks(TASKS_ROOT)


def test_task_inventory_count() -> None:
    """Ensure all 40 benchmark tasks (10 categories x 4) are complete and discoverable."""
    assert len(ALL_TASKS) == 40
    categories = {}
    for t in ALL_TASKS:
        categories[t.category] = categories.get(t.category, 0) + 1
    assert categories == {
        "algo_precision": 4,
        "bugfix_reverse": 4,
        "concurrency_races": 4,
        "long_context_debug": 4,
        "multi_hop_synthesis": 4,
        "patch_scope": 4,
        "security_hardening": 4,
        "spec_synthesis": 4,
        "terminal_ops": 4,
        "tool_restraint": 4,
    }


@pytest.mark.parametrize("task", ALL_TASKS, ids=lambda t: f"{t.category}/{t.task_id}")
def test_task_oracle_and_nop(task) -> None:
    res = run_oracle_and_nop(task)
    assert res["oracle_passed"] and res["oracle_reward"] == 1.0, res["oracle_stderr_tail"]
    assert (not res["nop_passed"]) and res["nop_reward"] == 0.0, res["nop_stderr_tail"]
    assert res["ok"]
