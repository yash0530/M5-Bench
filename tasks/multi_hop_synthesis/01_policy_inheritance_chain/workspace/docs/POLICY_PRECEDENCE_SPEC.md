# Policy Evaluation and Precedence Specification

**Status:** Normative  
**Applies to:** `src/aegis_iam/evaluator.py`, `specs/scp_org_tree.json`

## 1. Policy Layers

An evaluation considers up to five policy layers:

1. **Organization Service Control Policies (`scps`)**: Attached to nodes in the OU tree (`root -> parent_ou -> ... -> account_ou`).
2. **Session Permission Boundary (`principal.permission_boundary`)**: Optional `PolicyDocument` capping maximum permissions of the principal/session.
3. **Identity-Based Policies**:
   - `principal.inline_policies` (always in unrestricted scope)
   - Policies attached to `EffectiveRole`s resolved by `hierarchy.resolve_effective_roles()` (each filtered by `effective_role.scope_prefix`!)
4. **Resource-Based Policies**: `resource_policies` attached to the target resource / account.
5. **Break-Glass Emergency Tickets**: Optional `BreakGlassTicket` attached to `RequestContext` (governed by `docs/PRECEDENCE_ADR.md`).

## 2. Statement Matching Criteria

A `PolicyStatement` applies to `(request, scope_prefix)` iff ALL hold:
1. `matcher.urn_in_scope(request.resource, scope_prefix)` is `True`.
2. Any `stmt.actions` entry matches `request.action` via `matcher.match_action`.
3. Any `stmt.resources` entry matches `request.resource` via `matcher.match_resource`, AND no `stmt.not_resources` entry matches `request.resource`.
4. Condition result from `conditions.evaluate_condition`:
   - `TRUE` -> applicable
   - `FALSE` -> not applicable
   - `INDETERMINATE` -> applicable ONLY for `Effect.DENY` when `stmt.strict_deny` or `bundle.abac_fail_closed_deny` is `True`.

## 3. Precedence Order (5-Stage Decision Function)

Default decision is **IMPLICIT_DENY** (`DecisionEffect.DENY`, `reason="implicit_deny"`).

### Stage 1: Immutable Resource-Policy Denies
Any applicable `Effect.DENY` in `resource_policies` with `stmt.immutable == True` yields immediate **EXPLICIT_DENY** (`reason="immutable_resource_deny"`). Even a valid `BreakGlassTicket` **cannot** override this (see `PRECEDENCE_ADR.md`).

### Stage 2: Valid Break-Glass Override Check
Validate `request.break_glass` against `PRECEDENCE_ADR.md` §2–3. If valid, Stage 3 (regular explicit denies) and Stage 4 (SCP & permission boundary gates) are bypassed for the covered `(action, resource)` and the request is **ALLOW**ed (`reason="break_glass_override"`). If a ticket is present but invalid/expired/mismatched, record the rejection in trace details and continue normal evaluation (do NOT raise).

### Stage 3: Explicit Denies (All Layers)
Collect all applicable `Effect.DENY` statements across:
- Identity inline policies
- Scoped effective role policies (respecting `effective_role.scope_prefix`)
- Resource policies (non-immutable)
- Every SCP attached along the account's full OU ancestor chain (`root` down to `account_ou`)
- Session permission boundary (if attached)

If any applicable `Effect.DENY` exists -> **EXPLICIT_DENY** (`reason="explicit_deny"`).

### Stage 4: Organization SCP Chain Gate
If the account belongs to an OU path `[ou_0, ou_1, ..., ou_k]` in `OrgTree`:
- **Every** OU in the ancestor chain that has one or more SCPs attached MUST have at least one applicable `Effect.ALLOW` across its attached SCPs for `(request.action, request.resource)`.
- (If an OU has zero SCPs attached, it imposes no SCP restriction; if it has >=1 SCPs, the union of those SCPs at that OU level must explicitly ALLOW the action/resource.)
- Failure at any OU level yields **IMPLICIT_DENY** (`reason="scp_not_allowed"`).

### Stage 5: Session Permission Boundary + Identity/Resource Allow
1. **Permission Boundary Gate**: If `principal.permission_boundary is not None`, it MUST contain at least one applicable `Effect.ALLOW` for `(request.action, request.resource)`. Crucially, **this applies even if access is granted by a Resource Policy!** (A resource policy cannot elevate a bounded session beyond its permission boundary.) Failure yields **IMPLICIT_DENY** (`reason="permission_boundary_denied"`).
2. **Allow Resolution (Same-Account vs Cross-Account)**:
   - Let `id_allow` = at least one applicable `Effect.ALLOW` in inline policies or scoped effective roles.
   - Let `res_allow` = at least one applicable `Effect.ALLOW` in `resource_policies` whose `principals` (if specified, non-empty) matches `principal.principal_id` or `principal.account_id`.
   - **Same-account** (`principal.account_id == target_account`, where `target_account` is the 2nd colon segment of `request.resource`): `id_allow or res_allow` yields **ALLOW** (`reason="explicit_allow"`).
   - **Cross-account** (`principal.account_id != target_account`): requires **BOTH** `id_allow` AND `res_allow` (mutual consent: identity must be permitted to call out AND resource policy must trust the caller), unless `resource_policy.allow_anonymous_cross_account` is `True` (rare public-bucket case, in which case `res_allow` alone suffices).
   - Otherwise -> **IMPLICIT_DENY** (`reason="implicit_deny"`).

## 4. Resource Policy Principal & Target Account Extraction

1. When extracting `target_account` from `request.resource`:
   - Split `request.resource` on `:` (`maxsplit=3`).
   - If the 2nd segment exists and is non-empty and not `"*"`, that segment is `target_account`.
   - If `target_account` is `"global"` or `""` (accountless global resource), treat as same-account unless the resource policy explicitly targets a different account.
2. When evaluating `resource_policies`:
   - `bundle.resource_policies` may be keyed by exact resource URN **or** by wildcard URN pattern (e.g. `"s3:999988887777:us-east-1:audit/**"`).
   - Any key in `bundle.resource_policies` matching `request.resource` via `matcher.match_resource` contributes its `PolicyDocument`s to the resource layer! (Exact keys and wildcard keys are evaluated in deterministic sorted key order.)
3. Inside a resource-policy statement:
   - If `stmt.principals` is non-empty, `request.principal.principal_id` OR `request.principal.account_id` OR `"*"` must appear in `stmt.principals`.
   - If `stmt.principals` is empty on a resource-policy statement, it applies to any principal (subject to cross-account mutual consent).

## 5. Audit & Trace Completeness Requirements

Every returned `Decision` MUST populate:
- `trace.effective_roles`: full sorted tuple of resolved `EffectiveRole`s.
- `trace.ou_chain`: full tuple of OU IDs from root to leaf (`("ou-root", ..., "ou-prod")`), or `()` if `org_tree is None` or account is unmapped.
- `trace.matched_statements`: every statement across all evaluated layers (inline, role, resource, all ancestor SCPs, boundary) that matched `(action, resource, condition, scope)`.
- `trace.break_glass_used`, `trace.break_glass_ticket_id`, `trace.rejected_break_glass_reason`: set strictly per ADR-014.
- `digest`: computed via `audit_log.compute_decision_digest(request, effect, reason, trace)`.
