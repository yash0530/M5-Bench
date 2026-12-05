# AegisIAM Architecture Overview

AegisIAM implements a deterministic Policy Decision Point (PDP) designed around five sequential resolution stages. Every authorization request flows through the same pipeline so audit logs remain reproducible across hosts and Python versions.

## Pipeline Stages

```text
RequestContext
   │
   ├─► 1. hierarchy.py   Resolve direct roles + parent DAG + scoped delegations
   │                     Outputs: tuple[EffectiveRole, ...] with narrowed scope_prefix
   │
   ├─► 2. matcher.py     Match statement actions (case-normalized service prefix)
   │                     and segmented resource URNs (*, **, ?) + specificity score
   │
   ├─► 3. conditions.py  Evaluate ABAC condition trees under Kleene 3-valued logic
   │                     Outputs: TruthValue.{TRUE, FALSE, INDETERMINATE}
   │
   ├─► 4. evaluator.py   Assemble applicable statements across 5 policy layers:
   │                       - Principal inline policies
   │                       - Effective role policies (filtered by delegation scope!)
   │                       - Resource-based policies
   │                       - Organization SCP chain (root -> ... -> leaf OU)
   │                       - Session permission boundary
   │                     Apply BreakGlassTicket exception rules (ADR-014)
   │
   └─► 5. audit_log.py   Build canonical EvaluationTrace and deterministic SHA-256 digest
```

## Module Ownership and Invariants

- **`models.py` (frozen contracts)**: All request, policy, delegation, OU, break-glass, and decision types are immutable `@dataclass(frozen=True)` structures. Downstream consumers rely on exact field names and `DecisionEffect` enum values.
- **`audit_log.py` (frozen telemetry)**: Computes `decision_digest` over sorted matched statement IDs, effective roles, OU chain, and final effect. Any change to evaluation ordering or trace population is immediately observable in `AuditRecord`.
- **`hierarchy.py`**: Must never silently drop scope constraints or time bounds during multi-hop delegation expansion. Static role-parent cycles are structural errors (`HierarchyCycleError`); dynamic delegation chains are bounded by `max_depth`.
- **`matcher.py`**: Resource URNs are structured strings (`service:account:region:path/to/object`), never flat filesystem paths. Wildcard matching must preserve segment boundaries.
- **`conditions.py`**: Missing context attributes produce `TruthValue.INDETERMINATE`, never `False`. Callers inspect statement effect + strictness to decide whether `INDETERMINATE` fails closed (for `DENY`) or is not applicable (for `ALLOW`).
- **`evaluator.py`**: The PDP orchestrator. It does not re-implement matching, condition logic, or role traversal locally; it delegates to `hierarchy`, `matcher`, and `conditions` and composes their outputs strictly according to `POLICY_PRECEDENCE_SPEC.md` and `PRECEDENCE_ADR.md`.
