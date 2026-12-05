# Role Hierarchy and Scoped Delegation Specification

**Status:** Normative  
**Applies to:** `src/aegis_iam/hierarchy.py`, `specs/roles_matrix.json`

## 1. Static Role DAG

Roles may declare zero or more `parents: tuple[str, ...]`. Inheriting from a parent role grants all policies attached to that parent (transitively up to the roots), subject to any scope constraints accumulated along the path from the principal to the role.

### 1.1 Cycle Handling

- Static role definitions (`RoleDefinition.parents`) MUST form an acyclic directed graph.
- If resolving a principal's role set visits a static parent edge that creates a cycle (`A -> B -> A` or self-loop `A -> A`), `resolve_effective_roles()` MUST raise `HierarchyCycleError` naming the cycle path.
- Diamond inheritance (two distinct paths `A -> B -> D` and `A -> C -> D`) is valid and MUST NOT trigger `HierarchyCycleError`.

## 2. Dynamic Scoped Delegations

In addition to static `direct_roles`, a `RequestContext` may carry `delegations: tuple[DelegationGrant, ...]`. Each `DelegationGrant` specifies:

- `grantor_role`: role granting access
- `grantee_role`: role being delegated into the principal's effective role set
- `scope_prefix`: optional URN prefix (e.g., `"s3:111122223333:us-east-1:analytics/"`) or `None` for unrestricted
- `max_depth`: maximum additional inheritance hops allowed *beyond* the delegated role (`0` means only `grantee_role` itself, `1` means `grantee_role` and its immediate parents, etc.)
- `active_until`: optional UTC epoch integer timestamp (`int | None`)

### 2.1 Boundary Inclusivity for `active_until`

A delegation grant is active at `request.timestamp_utc` if and only if:
- `grant.active_until is None` OR `request.timestamp_utc <= grant.active_until`.

Boundary equality (`timestamp_utc == active_until`) is **active** (inclusive). Grants where `timestamp_utc > active_until` MUST be ignored completely (including their transitive parents).

### 2.2 Depth Accounting (`max_depth`)

- Direct roles have `depth = 0` and unlimited static parent depth (unless an explicit `max_role_depth` config is passed).
- When entering `grantee_role` via a `DelegationGrant`:
  - `grantee_role` enters at delegation-relative `hop = 0`.
  - If `hop > grant.max_depth`, that branch terminates (do not raise an error; simply stop expanding deeper parents along that delegation edge).
  - For example, `max_depth = 0` admits `grantee_role` itself (`hop = 0`) and does not expand `grantee_role.parents` (`hop = 1`).

## 3. Scope Narrowing Across Multi-Hop Chains

When a role is reached through one or more scoped edges (a `DelegationGrant.scope_prefix` or a `RoleDefinition.default_scope_prefix`), the effective scope along that path is the **intersection** (the more specific / narrower prefix) of all non-`None` prefixes on the path:

Let `narrow_scope(a, b)` be defined over two optional URN prefixes:
1. If `a is None`: return `b`.
2. If `b is None`: return `a`.
3. Strip trailing `*` / `**` wildcards ONLY when checking containment, or compare canonical URN prefixes using `matcher.is_prefix_narrower_or_equal`:
   - If `b` starts with `a` (at a URN delimiter `:` or `/`, or exact equality), `b` is narrower -> return `b`.
   - If `a` starts with `b` (at a URN delimiter `:` or `/`, or exact equality), `a` is narrower -> return `a`.
   - If `a` and `b` are disjoint (neither is a prefix of the other, e.g., `"s3:111:us-east-1:a/"` and `"s3:111:us-east-1:b/"`), their intersection is **empty** (`UNSATISFIABLE_SCOPE`), so no resource can match that path!

### 3.1 Diamond & Multi-Path Merging

If the same `role_id` is reachable via multiple paths (for example, once directly with `scope_prefix=None` and once via a scoped delegation, or via two different delegations with `scope_A` and `scope_B`):
- **MUST NOT** arbitrarily keep only the first visited path in BFS!
- Each `(role_id, effective_scope)` pair with a distinct non-empty scope MUST be preserved in the returned `EffectiveRole` entries (or merged such that a `None` unrestricted path dominates narrower paths for the same role, while two distinct scoped paths both remain evaluable).
- Preserving distinct `(role_id, effective_scope, min_depth)` entries sorted deterministically by `(depth, role_id, effective_scope or "")` ensures `evaluator.py` enforces each path's scope independently without widening a scoped delegation or accidentally hiding an unrestricted direct role behind an earlier scoped delegation.

## 4. Enforcement by `evaluator.py`

An `EffectiveRole` with `scope_prefix is not None` applies its attached role policies **only** when `matcher.urn_in_scope(request.resource, effective_role.scope_prefix)` holds. If `effective_role.scope_prefix` is the empty/unsatisfiable sentinel, no statements from that `EffectiveRole` entry may match.

## 5. Grantor Validation & Multi-Hop Delegation Chaining Rules

1. A `DelegationGrant(grant_id, grantor_role, grantee_role, scope_prefix, max_depth, active_until)` grants `grantee_role` to the principal for the current request **only** if:
   - `grant.active_until is None` or `request.timestamp_utc <= grant.active_until` (boundary inclusive), AND
   - `grant.grantee_role` exists in `roles` (unknown roles raise `UnknownRoleError`).
2. When `grantee_role` itself has parents in `roles`, each parent hop increments `depth` by `1` and decrements remaining delegation depth (`deleg_remaining`) by `1`.
   - At `grantee_role`, `deleg_remaining = grant.max_depth`.
   - Expansion continues to `grantee_role.parents` whenever `deleg_remaining > 0` (`deleg_remaining == 0` admits `grantee_role` itself and stops).
3. Along each parent edge `u -> v`, the inherited scope MUST be narrowed by `narrow_scope(current_scope, roles[v].default_scope_prefix)`:
   - Example: if a delegation grants `scope_prefix = "s3:111122223333:us-east-1:analytics/2026/"` on `finance-analyst`, and `finance-analyst` inherits `analytics-reader` (`default_scope_prefix = "s3:111122223333:us-east-1:analytics/"`), the narrower prefix is `"s3:111122223333:us-east-1:analytics/2026/"` (NOT `"s3:111122223333:us-east-1:analytics/"`!).
   - Conversely, if the delegation grants `"s3:111122223333:us-east-1:analytics/"` and a parent role has `default_scope_prefix = "s3:111122223333:us-east-1:analytics/2026/"`, narrowing selects `"s3:111122223333:us-east-1:analytics/2026/"`.
   - If the delegation grants `"s3:111122223333:us-east-1:billing/"` and a parent role has `default_scope_prefix = "s3:111122223333:us-east-1:analytics/"`, the prefixes are disjoint and `narrow_scope` MUST return `UNSATISFIABLE_SCOPE` (`"__UNSATISFIABLE__"`).
4. **Path Deduplication Key**:
   - Two visits to the same `role_id` are duplicates **only** if they carry the identical `(role_id, scope_prefix)` pair!
   - If `(role_id, None)` has already been emitted (unrestricted access to `role_id`), narrower `(role_id, scope)` entries are redundant, though keeping minimal depth per `(role_id, scope_prefix)` is required.
   - Crucially, if `(role_id, scoped_prefix)` is visited first (e.g. via a delegation at `depth=0`) and `(role_id, None)` is visited later (e.g. via a direct parent chain at `depth=1`), `(role_id, None)` MUST NOT be discarded! Both paths must be evaluated (or `(role_id, None)` retained alongside `(role_id, scoped_prefix)`).
