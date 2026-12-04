# QuerySmith — Relational Cost-Based Query Planner & Execution Engine

`querysmith` is an offline relational query optimizer and in-memory execution
engine supporting SQL-style three-valued `NULL` logic, predicate and projection
pushdown, Selinger/DP join reordering, and physical operator selection.

## Architecture

1. **Expression AST & Three-Valued Logic (`querysmith.types`)**:
   Implements typed expressions (`Col`, `Lit`, `BinOp`, `IsNull`, `Coalesce`,
   `And`, `Or`, `Not`) with strict SQL three-valued logic (`True`, `False`, `None`).

2. **Statistics Catalog & Cardinality Model (`querysmith.catalog`, `querysmith.cardinality`)**:
   Tracks table row counts, NDV (`distinct_count`), and `null_fraction` per column
   to estimate filter selectivity, join fanout, and operator cost.

3. **Logical & Physical Algebra (`querysmith.logical`, `querysmith.physical`)**:
   Logical nodes (`Scan`, `Filter`, `Project`, `Join`, `Aggregate`, `Sort`) are
   transformed by the optimizer into physical operators (`SeqScan`, `HashJoin`,
   `NestedLoopJoin`, `PhysicalFilter`, `PhysicalProject`, `HashAggregate`,
   `PhysicalSort`).

4. **Optimization Pipeline (`querysmith.pushdown`, `querysmith.reorder`, `querysmith.planner`)**:
   - Conjunctive predicate splitting & pushdown across joins
   - Cost-based join reordering respecting outer-join commutativity/associativity barriers
   - Column projection pruning
   - Physical join selection (`HashJoin` vs `NestedLoopJoin`)

5. **Dual Execution Engine (`querysmith.executor`)**:
   Supports both direct reference evaluation of `LogicalPlan` trees and
   optimized execution of `PhysicalPlan` trees.

## Running Tests

```bash
pytest -q
```

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- [docs/OPTIMIZER_RULES.md](docs/OPTIMIZER_RULES.md)
- [specs/tpch_mini_catalog.json](specs/tpch_mini_catalog.json)
