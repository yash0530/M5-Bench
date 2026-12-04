"""Cost-based dynamic-programming join reorderer."""
from __future__ import annotations

from .cardinality import estimate_plan_cost
from .catalog import Catalog
from .logical import Aggregate, Filter, Join, JoinType, LogicalPlan, Project, Sort, output_columns
from .types import Expr, combine_conjuncts, expr_columns, split_conjuncts


def _extract_join_group(
    plan: LogicalPlan,
) -> tuple[list[LogicalPlan], list[Expr]]:
    """Flatten join tree into leaf subplans and join predicates."""
    if isinstance(plan, Join) and plan.kind in (JoinType.INNER, JoinType.LEFT):
        # BUG: Treats JoinType.LEFT as freely reorderable alongside JoinType.INNER,
        # discarding the outer-join barrier and join kind!
        l_leaves, l_preds = _extract_join_group(plan.left)
        r_leaves, r_preds = _extract_join_group(plan.right)
        preds = l_preds + r_preds + split_conjuncts(plan.on)
        return l_leaves + r_leaves, preds
    return [plan], []


def _dp_reorder_inner(
    leaves: list[LogicalPlan],
    predicates: list[Expr],
    catalog: Catalog,
) -> LogicalPlan:
    """Selinger-style subset DP over a set of inner-joinable subplans."""
    n = len(leaves)
    if n == 1:
        if predicates:
            pred = combine_conjuncts(predicates)
            assert pred is not None
            return Filter(pred, leaves[0])
        return leaves[0]

    leaf_cols: list[set[str]] = [set(output_columns(leaf, catalog)) for leaf in leaves]
    pred_refs: list[tuple[Expr, set[str]]] = [(p, expr_columns(p)) for p in predicates]

    best_plan: dict[int, LogicalPlan] = {}
    best_cost: dict[int, float] = {}
    mask_cols: dict[int, set[str]] = {}

    for i, leaf in enumerate(leaves):
        m = 1 << i
        best_plan[m] = leaf
        best_cost[m] = estimate_plan_cost(leaf, catalog)
        mask_cols[m] = set(leaf_cols[i])

    full_mask = (1 << n) - 1
    for mask in range(1, full_mask + 1):
        if mask.bit_count() <= 1:
            continue
        cols_union: set[str] = set()
        for i in range(n):
            if mask & (1 << i):
                cols_union |= leaf_cols[i]
        mask_cols[mask] = cols_union

        # Enumerate non-empty proper subsets
        sub = (mask - 1) & mask
        while sub > 0:
            other = mask ^ sub
            if other > 0 and sub in best_plan and other in best_plan:
                lcols = mask_cols[sub]
                rcols = mask_cols[other]
                join_preds = [
                    p
                    for p, refs in pred_refs
                    if refs <= cols_union and not (refs <= lcols) and not (refs <= rcols)
                ]
                # Avoid disconnected cross-joins unless no connected split exists
                has_edge = bool(join_preds)
                cand = Join(
                    JoinType.INNER,
                    best_plan[sub],
                    best_plan[other],
                    combine_conjuncts(join_preds),
                )
                cost = estimate_plan_cost(cand, catalog)
                if not has_edge:
                    cost += 1e12
                if mask not in best_cost or cost < best_cost[mask]:
                    best_cost[mask] = cost
                    best_plan[mask] = cand
            sub = (sub - 1) & mask

    result = best_plan[full_mask]
    # Any predicates referencing columns from only 1 leaf that weren't placed as join ON
    single_leaf_preds = [
        p for p, refs in pred_refs if any(refs <= lc for lc in leaf_cols)
    ]
    if single_leaf_preds:
        pred = combine_conjuncts(single_leaf_preds)
        assert pred is not None
        result = Filter(pred, result)
    return result


def reorder_joins(plan: LogicalPlan, catalog: Catalog) -> LogicalPlan:
    """Reorder joins using DP cost estimation while preserving relational semantics."""
    if isinstance(plan, Filter):
        return Filter(plan.predicate, reorder_joins(plan.child, catalog))
    if isinstance(plan, Project):
        return Project(plan.expressions, reorder_joins(plan.child, catalog))
    if isinstance(plan, Aggregate):
        return Aggregate(plan.group_by, plan.aggs, reorder_joins(plan.child, catalog))
    if isinstance(plan, Sort):
        return Sort(plan.keys, reorder_joins(plan.child, catalog))
    if isinstance(plan, Join):
        if plan.kind in (JoinType.INNER, JoinType.LEFT):
            raw_leaves, preds = _extract_join_group(plan)
            opt_leaves = [reorder_joins(leaf, catalog) for leaf in raw_leaves]
            return _dp_reorder_inner(opt_leaves, preds, catalog)
        return Join(
            plan.kind,
            reorder_joins(plan.left, catalog),
            reorder_joins(plan.right, catalog),
            plan.on,
        )
    return plan
