"""End-to-end logical-to-physical query planner."""
from __future__ import annotations

from .cardinality import estimate_plan_cost, estimate_rows
from .catalog import Catalog
from .logical import (
    Aggregate,
    Filter,
    Join,
    LogicalPlan,
    Project,
    Scan,
    Sort,
    output_columns,
)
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
from .pushdown import prune_projections, push_predicates
from .reorder import reorder_joins
from .types import BinOp, Col, Expr, combine_conjuncts, split_conjuncts


def _extract_equi_keys(
    on: Expr | None,
    lcols: set[str],
    rcols: set[str],
) -> tuple[tuple[str, ...], tuple[str, ...], Expr | None]:
    left_keys: list[str] = []
    right_keys: list[str] = []
    residual: list[Expr] = []

    for c in split_conjuncts(on):
        if isinstance(c, BinOp) and c.op == "=" and isinstance(c.left, Col) and isinstance(c.right, Col):
            ln, rn = c.left.name, c.right.name
            if ln in lcols and rn in rcols:
                left_keys.append(ln)
                right_keys.append(rn)
                continue
            if rn in lcols and ln in rcols:
                left_keys.append(rn)
                right_keys.append(ln)
                continue
        residual.append(c)

    return tuple(left_keys), tuple(right_keys), combine_conjuncts(residual)


def to_physical(plan: LogicalPlan, catalog: Catalog) -> PhysicalPlan:
    """Lower an optimized LogicalPlan into a cost-annotated PhysicalPlan."""
    rows = estimate_rows(plan, catalog)
    cost = estimate_plan_cost(plan, catalog)

    if isinstance(plan, Scan):
        cols = output_columns(plan, catalog)
        return SeqScan(plan.table, plan.alias, cols, estimated_rows=rows, estimated_cost=cost)

    if isinstance(plan, Filter):
        return PhysicalFilter(
            plan.predicate,
            to_physical(plan.child, catalog),
            estimated_rows=rows,
            estimated_cost=cost,
        )

    if isinstance(plan, Project):
        return PhysicalProject(
            plan.expressions,
            to_physical(plan.child, catalog),
            estimated_rows=rows,
            estimated_cost=cost,
        )

    if isinstance(plan, Aggregate):
        return HashAggregate(
            plan.group_by,
            plan.aggs,
            to_physical(plan.child, catalog),
            estimated_rows=rows,
            estimated_cost=cost,
        )

    if isinstance(plan, Sort):
        return PhysicalSort(
            plan.keys,
            to_physical(plan.child, catalog),
            estimated_rows=rows,
            estimated_cost=cost,
        )

    if isinstance(plan, Join):
        p_left = to_physical(plan.left, catalog)
        p_right = to_physical(plan.right, catalog)
        lcols = set(output_columns(plan.left, catalog))
        rcols_tup = output_columns(plan.right, catalog)
        rcols = set(rcols_tup)
        lkeys, rkeys, residual = _extract_equi_keys(plan.on, lcols, rcols)
        if lkeys:
            return HashJoin(
                kind=plan.kind,
                left=p_left,
                right=p_right,
                left_keys=lkeys,
                right_keys=rkeys,
                residual=residual,
                right_columns=rcols_tup,
                estimated_rows=rows,
                estimated_cost=cost,
            )
        return NestedLoopJoin(
            kind=plan.kind,
            left=p_left,
            right=p_right,
            on=plan.on,
            right_columns=rcols_tup,
            estimated_rows=rows,
            estimated_cost=cost,
        )

    raise TypeError(f"unsupported logical node: {type(plan)!r}")


def optimize(plan: LogicalPlan, catalog: Catalog) -> PhysicalPlan:
    """Run full optimization pipeline and return a PhysicalPlan."""
    step1 = push_predicates(plan, catalog)
    step2 = reorder_joins(step1, catalog)
    step3 = prune_projections(step2, catalog)
    return to_physical(step3, catalog)
