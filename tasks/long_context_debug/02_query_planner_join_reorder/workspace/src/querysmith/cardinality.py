"""Cardinality and cost estimation using catalog statistics."""
from __future__ import annotations

from .catalog import Catalog
from .logical import Aggregate, Filter, Join, JoinType, LogicalPlan, Project, Scan, Sort
from .types import And, BinOp, Col, Expr, IsNull, Lit, Not, Or, split_conjuncts


def _lookup_col_ndv(col_name: str, catalog: Catalog, alias_map: dict[str, str]) -> tuple[int, float]:
    if "." in col_name:
        qual, bare = col_name.split(".", 1)
        table = alias_map.get(qual, qual)
        cs = catalog.column_stats(table, bare)
        if cs is not None:
            return cs.distinct_count, cs.null_fraction
    return 100, 0.0


def collect_alias_map(plan: LogicalPlan) -> dict[str, str]:
    if isinstance(plan, Scan):
        return {plan.qualifier: plan.table}
    if isinstance(plan, (Filter, Project, Aggregate, Sort)):
        return collect_alias_map(plan.child)
    if isinstance(plan, Join):
        out = collect_alias_map(plan.left)
        out.update(collect_alias_map(plan.right))
        return out
    return {}


def estimate_selectivity(expr: Expr | None, catalog: Catalog, alias_map: dict[str, str]) -> float:
    """Estimate filter selectivity in (0.0, 1.0]."""
    if expr is None:
        return 1.0
    if isinstance(expr, And):
        return max(1e-4, estimate_selectivity(expr.left, catalog, alias_map) * estimate_selectivity(expr.right, catalog, alias_map))
    if isinstance(expr, Or):
        s1 = estimate_selectivity(expr.left, catalog, alias_map)
        s2 = estimate_selectivity(expr.right, catalog, alias_map)
        return min(1.0, max(1e-4, s1 + s2 - s1 * s2))
    if isinstance(expr, Not):
        return max(1e-4, 1.0 - estimate_selectivity(expr.expr, catalog, alias_map))
    if isinstance(expr, IsNull):
        if isinstance(expr.expr, Col):
            _, nf = _lookup_col_ndv(expr.expr.name, catalog, alias_map)
            s = nf if not expr.negated else (1.0 - nf)
            return max(0.01, min(1.0, s))
        return 0.1 if not expr.negated else 0.9
    if isinstance(expr, BinOp):
        if expr.op == "=":
            if isinstance(expr.left, Col) and isinstance(expr.right, Lit):
                ndv, nf = _lookup_col_ndv(expr.left.name, catalog, alias_map)
                return max(1e-4, (1.0 - nf) / max(1, ndv))
            if isinstance(expr.right, Col) and isinstance(expr.left, Lit):
                ndv, nf = _lookup_col_ndv(expr.right.name, catalog, alias_map)
                return max(1e-4, (1.0 - nf) / max(1, ndv))
            if isinstance(expr.left, Col) and isinstance(expr.right, Col):
                ndv_l, nf_l = _lookup_col_ndv(expr.left.name, catalog, alias_map)
                ndv_r, nf_r = _lookup_col_ndv(expr.right.name, catalog, alias_map)
                return max(1e-4, (1.0 - nf_l) * (1.0 - nf_r) / max(1, max(ndv_l, ndv_r)))
        if expr.op in ("<", "<=", ">", ">="):
            return 0.33
        if expr.op == "!=":
            return 0.9
    return 0.25


def estimate_rows(plan: LogicalPlan, catalog: Catalog) -> float:
    """Estimate output cardinality of ``plan``."""
    if isinstance(plan, Scan):
        return float(catalog.table(plan.table).row_count)
    if isinstance(plan, Filter):
        child_rows = estimate_rows(plan.child, catalog)
        sel = estimate_selectivity(plan.predicate, catalog, collect_alias_map(plan.child))
        return max(1.0, child_rows * sel)
    if isinstance(plan, (Project, Sort)):
        return estimate_rows(plan.child, catalog)
    if isinstance(plan, Aggregate):
        child_rows = estimate_rows(plan.child, catalog)
        if not plan.group_by:
            return 1.0
        return max(1.0, min(child_rows, child_rows * 0.25))
    if isinstance(plan, Join):
        lrows = estimate_rows(plan.left, catalog)
        rrows = estimate_rows(plan.right, catalog)
        if plan.kind in (JoinType.SEMI, JoinType.ANTI):
            return max(1.0, lrows * (0.4 if plan.kind is JoinType.SEMI else 0.6))
        aliases = collect_alias_map(plan)
        sel = 1.0
        for c in split_conjuncts(plan.on):
            sel *= estimate_selectivity(c, catalog, aliases)
        inner = max(1.0, lrows * rrows * sel)
        if plan.kind is JoinType.LEFT:
            return max(lrows, inner)
        return inner
    return 100.0


def estimate_plan_cost(plan: LogicalPlan, catalog: Catalog) -> float:
    """Cumulative cost heuristic preferring small intermediate join results."""
    if isinstance(plan, Scan):
        return float(catalog.table(plan.table).row_count)
    if isinstance(plan, (Filter, Project)):
        return estimate_plan_cost(plan.child, catalog) + 0.1 * estimate_rows(plan.child, catalog)
    if isinstance(plan, Sort):
        r = estimate_rows(plan.child, catalog)
        return estimate_plan_cost(plan.child, catalog) + r * 2.0
    if isinstance(plan, Aggregate):
        r = estimate_rows(plan.child, catalog)
        return estimate_plan_cost(plan.child, catalog) + r * 1.5
    if isinstance(plan, Join):
        lc = estimate_plan_cost(plan.left, catalog)
        rc = estimate_plan_cost(plan.right, catalog)
        lr = estimate_rows(plan.left, catalog)
        rr = estimate_rows(plan.right, catalog)
        out = estimate_rows(plan, catalog)
        return lc + rc + lr + 1.2 * rr + 0.5 * out
    return 0.0
