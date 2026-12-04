"""Static schema and expression binding validator for LogicalPlan trees."""
from __future__ import annotations

from .catalog import Catalog
from .errors import SchemaError
from .logical import Aggregate, Filter, Join, LogicalPlan, Project, Scan, Sort, output_columns
from .types import expr_columns


def validate_logical_plan(plan: LogicalPlan, catalog: Catalog) -> tuple[str, ...]:
    """Validate table/column existence and expression bindings; return output schema."""
    if isinstance(plan, Scan):
        tstats = catalog.table(plan.table)
        avail = set(tstats.qualified_columns(plan.alias))
        if plan.columns is not None:
            missing = [c for c in plan.columns if c not in avail]
            if missing:
                raise SchemaError(f"Scan({plan.table}) references unknown columns {missing}")
            return plan.columns
        return tstats.qualified_columns(plan.alias)

    if isinstance(plan, Filter):
        cols = validate_logical_plan(plan.child, catalog)
        missing = sorted(expr_columns(plan.predicate) - set(cols))
        if missing:
            raise SchemaError(f"Filter predicate references unknown columns {missing}")
        return cols

    if isinstance(plan, Project):
        cols = set(validate_logical_plan(plan.child, catalog))
        out_names: list[str] = []
        for name, expr in plan.expressions:
            missing = sorted(expr_columns(expr) - cols)
            if missing:
                raise SchemaError(f"Project({name}) references unknown columns {missing}")
            if name in out_names:
                raise SchemaError(f"duplicate projected column {name!r}")
            out_names.append(name)
        return tuple(out_names)

    if isinstance(plan, Aggregate):
        cols = set(validate_logical_plan(plan.child, catalog))
        for g in plan.group_by:
            if g not in cols:
                raise SchemaError(f"Aggregate group_by references unknown column {g!r}")
        seen: set[str] = set(plan.group_by)
        out_names = list(plan.group_by)
        for agg in plan.aggs:
            if agg.col is not None and agg.col not in cols:
                raise SchemaError(f"Aggregate({agg.alias}) references unknown column {agg.col!r}")
            if agg.alias in seen:
                raise SchemaError(f"duplicate aggregate output alias {agg.alias!r}")
            seen.add(agg.alias)
            out_names.append(agg.alias)
        return tuple(out_names)

    if isinstance(plan, Sort):
        cols = validate_logical_plan(plan.child, catalog)
        col_set = set(cols)
        for k, _ in plan.keys:
            if k not in col_set:
                raise SchemaError(f"Sort key {k!r} not in child output {cols}")
        return cols

    if isinstance(plan, Join):
        lcols = validate_logical_plan(plan.left, catalog)
        rcols = validate_logical_plan(plan.right, catalog)
        overlap = set(lcols) & set(rcols)
        if overlap:
            raise SchemaError(f"Join inputs share ambiguous columns {sorted(overlap)}")
        if plan.on is not None:
            combined = set(lcols) | set(rcols)
            missing = sorted(expr_columns(plan.on) - combined)
            if missing:
                raise SchemaError(f"Join ON references unknown columns {missing}")
        return output_columns(plan, catalog)

    raise TypeError(f"unsupported logical node: {type(plan)!r}")
