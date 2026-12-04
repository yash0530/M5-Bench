"""Workflow JSON serialization, deserialization, and critical-path analysis."""
from __future__ import annotations

import json
from typing import Any

from .graph import WorkflowDAG
from .models import EdgeKind, TaskSpec, TriggerRule


def dag_to_json(dag: WorkflowDAG) -> str:
    """Serialize ``dag`` deterministically to JSON."""
    tasks = []
    for tid in dag.task_ids():
        spec = dag.task(tid)
        tasks.append(
            {
                "task_id": spec.task_id,
                "duration_ticks": spec.duration_ticks,
                "priority": spec.priority,
                "max_retries": spec.max_retries,
                "retry_backoff_ticks": spec.retry_backoff_ticks,
                "resources": dict(sorted(spec.resources.items())),
                "trigger_rule": spec.trigger_rule.value,
            }
        )
    edges = [
        {"upstream": e.upstream, "downstream": e.downstream, "kind": e.kind.value}
        for e in dag.edges()
    ]
    return json.dumps({"tasks": tasks, "edges": edges}, sort_keys=True, indent=2)


def dag_from_json(raw: str) -> WorkflowDAG:
    """Deserialize a JSON workflow specification into a validated ``WorkflowDAG``."""
    doc: dict[str, Any] = json.loads(raw)
    dag = WorkflowDAG()
    for t in doc.get("tasks", []):
        dag.add_task(
            TaskSpec(
                task_id=str(t["task_id"]),
                duration_ticks=int(t.get("duration_ticks", 1)),
                priority=int(t.get("priority", 0)),
                max_retries=int(t.get("max_retries", 0)),
                retry_backoff_ticks=int(t.get("retry_backoff_ticks", 1)),
                resources={str(k): int(v) for k, v in t.get("resources", {}).items()},
                trigger_rule=TriggerRule(t.get("trigger_rule", "ALL_SUCCESS")),
            )
        )
    for e in doc.get("edges", []):
        dag.add_edge(str(e["upstream"]), str(e["downstream"]), EdgeKind(e.get("kind", "DATA")))
    dag.validate()
    return dag


def estimate_critical_path_ticks(dag: WorkflowDAG) -> int:
    """Compute longest-duration path (in ticks) assuming unbounded cluster capacity."""
    order = dag.topological_order()
    longest: dict[str, int] = {}
    for tid in order:
        ups = dag.upstream_ids(tid)
        base = max((longest[u] for u in ups), default=0)
        longest[tid] = base + dag.task(tid).duration_ticks
    return max(longest.values(), default=0)
