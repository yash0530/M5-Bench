"""Plan formatting and structural validation utilities."""
from __future__ import annotations

from .logical import Aggregate, Filter, Join, LogicalPlan, Project, Scan, Sort
from .physical import (
    HashAggregate,
    HashJoin,
    NestedLoopJoin,
    PhysicalFilter,
    PhysicalPlan,
    PhysicalProject,
    PhysicalSort,
    SeqScan,
)


def format_logical_plan(plan: LogicalPlan, indent: int = 0) -> str:
    pad = "  " * indent
    if isinstance(plan, Scan):
        cols = f" cols={list(plan.columns)}" if plan.columns else ""
        alias = f" AS {plan.alias}" if plan.alias else ""
        return f"{pad}Scan({plan.table}{alias}{cols})"
    if isinstance(plan, Filter):
        return f"{pad}Filter({plan.predicate})\n{format_logical_plan(plan.child, indent + 1)}"
    if isinstance(plan, Project):
        names = [n for n, _ in plan.expressions]
        return f"{pad}Project({names})\n{format_logical_plan(plan.child, indent + 1)}"
    if isinstance(plan, Aggregate):
        aggs = [f"{a.func.value}({a.col or '*'}) AS {a.alias}" for a in plan.aggs]
        return f"{pad}Aggregate(group={list(plan.group_by)}, aggs={aggs})\n{format_logical_plan(plan.child, indent + 1)}"
    if isinstance(plan, Sort):
        return f"{pad}Sort({list(plan.keys)})\n{format_logical_plan(plan.child, indent + 1)}"
    if isinstance(plan, Join):
        return (
            f"{pad}Join({plan.kind.value}, on={plan.on})\n"
            f"{format_logical_plan(plan.left, indent + 1)}\n"
            f"{format_logical_plan(plan.right, indent + 1)}"
        )
    return f"{pad}{plan!r}"


def format_physical_plan(plan: PhysicalPlan, indent: int = 0) -> str:
    pad = "  " * indent
    cost_str = f"rows={plan.estimated_rows:.1f}, cost={plan.estimated_cost:.1f}"
    if isinstance(plan, SeqScan):
        return f"{pad}SeqScan({plan.table} AS {plan.alias or plan.table}, {cost_str})"
    if isinstance(plan, PhysicalFilter):
        return f"{pad}PhysicalFilter({plan.predicate}, {cost_str})\n{format_physical_plan(plan.child, indent + 1)}"
    if isinstance(plan, PhysicalProject):
        names = [n for n, _ in plan.expressions]
        return f"{pad}PhysicalProject({names}, {cost_str})\n{format_physical_plan(plan.child, indent + 1)}"
    if isinstance(plan, HashAggregate):
        return f"{pad}HashAggregate(group={list(plan.group_by)}, {cost_str})\n{format_physical_plan(plan.child, indent + 1)}"
    if isinstance(plan, PhysicalSort):
        return f"{pad}PhysicalSort({list(plan.keys)}, {cost_str})\n{format_physical_plan(plan.child, indent + 1)}"
    if isinstance(plan, HashJoin):
        return (
            f"{pad}HashJoin({plan.kind.value}, keys={list(zip(plan.left_keys, plan.right_keys))}, {cost_str})\n"
            f"{format_physical_plan(plan.left, indent + 1)}\n"
            f"{format_physical_plan(plan.right, indent + 1)}"
        )
    if isinstance(plan, NestedLoopJoin):
        return (
            f"{pad}NestedLoopJoin({plan.kind.value}, on={plan.on}, {cost_str})\n"
            f"{format_physical_plan(plan.left, indent + 1)}\n"
            f"{format_physical_plan(plan.right, indent + 1)}"
        )
    return f"{pad}{plan!r}"


def count_operators(plan: PhysicalPlan) -> dict[str, int]:
    counts: dict[str, int] = {}

    def walk(node: PhysicalPlan) -> None:
        name = type(node).__name__
        counts[name] = counts.get(name, 0) + 1
        if isinstance(node, (PhysicalFilter, PhysicalProject, HashAggregate, PhysicalSort)):
            walk(node.child)
        elif isinstance(node, (HashJoin, NestedLoopJoin)):
            walk(node.left)
            walk(node.right)

    walk(plan)
    return counts
