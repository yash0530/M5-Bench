# AegisIAM Compliance Matrix & Worked Multi-Hop Examples

This document records the canonical compliance invariants verified during quarterly security audits.

## 1. Cross-Layer Precedence Summary Matrix

| Scenario | Immutable Resource DENY | Valid Break-Glass | Any Non-Immutable DENY | Every Ancestor SCP Allows | Permission Boundary Allows | Identity / Resource Allow | Final Decision |
|---|---|---|---|---|---|---|---|
| Legal hold / PCI freeze (`immutable=True`) | Yes | Yes or No | * | * | * | * | **DENY** (`immutable_resource_deny`) |
| Sev-1 override (`mfa=True`, exact match, distinct approver) | No | Yes | Yes or No | Yes or No | Yes or No | Yes or No | **ALLOW** (`break_glass_override`) |
| Explicit deny in role/inline/SCP/boundary | No | No | Yes | * | * | * | **DENY** (`explicit_deny`) |
| Ancestor OU SCP omits allow | No | No | No | No | * | * | **DENY** (`scp_not_allowed`) |
| Boundary attached, missing allow (even if resource policy allows) | No | No | No | Yes | No | Yes | **DENY** (`permission_boundary_denied`) |
| Same-account: identity OR resource allow | No | No | No | Yes | Yes | Yes (either) | **ALLOW** (`explicit_allow`) |
| Cross-account (non-anonymous): identity AND resource allow | No | No | No | Yes | Yes | Both | **ALLOW** (`explicit_allow`) |
| Cross-account with only resource allow (`allow_anonymous_cross_account=False`) | No | No | No | Yes | Yes | Resource only | **DENY** (`implicit_deny`) |

## 2. Worked Multi-Hop Trace Examples

### Example A: Delegated Scope Narrowing + URN Wildcards + Boundary

- Principal `alice` (account `111122223333`) has no direct roles, holds a `DelegationGrant(grantee_role="finance-analyst", scope_prefix="s3:111122223333:us-east-1:analytics/2026/*", max_depth=1, active_until=1700001000)`.
- `finance-analyst` has parent `analytics-reader` whose `default_scope_prefix` is `"s3:111122223333:us-east-1:analytics/"`.
- Request arrives at `timestamp_utc=1700001000` (boundary-inclusive!) for `action="S3:GetObject"` on `"s3:111122223333:us-east-1:analytics/2026/q1.parquet"`:
  1. `hierarchy`: grant is active (`<= 1700001000`); `finance-analyst` is at `depth=0` with `scope="s3:111122223333:us-east-1:analytics/2026/*"`; parent `analytics-reader` is at `depth=1` (`<= max_depth=1`) and `narrow_scope("s3:111122223333:us-east-1:analytics/2026/*", "s3:111122223333:us-east-1:analytics/")` MUST stay `"s3:111122223333:us-east-1:analytics/2026/*"` (narrower!).
  2. `matcher`: `"S3:GetObject"` matches `"s3:GetObject"` (case-insensitive service prefix). If `alice` instead requested `.../analytics/2025/q1.parquet`, `urn_in_scope` returns `False`.
  3. `evaluator`: if `alice` has a `permission_boundary` allowing `s3:GetObject` on `s3:111122223333:us-east-1:analytics/**`, decision is `ALLOW`.

### Example B: Three-Valued Kleene ABAC + Fail-Closed Strict Deny

- Statement `prod-deny-unencrypted` has `effect=DENY`, `strict_deny=True`, and `condition={"not_of": {"op": "string_equals", "key": "tls_encrypted", "value": "true"}}`.
- Request omits `"tls_encrypted"` from `request.attributes`.
- `evaluate_condition` yields `INDETERMINATE` (inner leaf is `INDETERMINATE`; `not_of(INDETERMINATE)` is `INDETERMINATE`).
- Because `effect == DENY` and `strict_deny == True` (or `abac_fail_closed_deny=True`), `evaluator` treats the statement as matching and returns `DENY` (`explicit_deny`).

### Example C: Cross-Account Mutual Consent + Permission Boundary Enforcement

- Principal `auditor` in account `111122223333` (`ou-prod`) accesses `s3:999988887777:us-east-1:audit/2026/events.parquet` with action `s3:GetObject`.
- Even if `respol-audit-vault` grants `ALLOW` to principal `111122223333`:
  1. **Ancestor OU SCP chain**: `ou-root -> ou-workloads -> ou-prod` MUST ALL allow `s3:GetObject` under the request attributes (`region="us-east-1"`).
  2. **Permission boundary**: If `auditor` carries `boundary-analytics-readonly` (which only allows `s3:111122223333:...`), the request MUST be denied with `reason="permission_boundary_denied"` — a resource policy in account `999988887777` cannot escape the session boundary in `111122223333`.
  3. **Cross-account mutual consent**: If `auditor` has no permission boundary, both `id_allow` (from `security-auditor` role) AND `res_allow` (from `respol-audit-vault`) must match. If `auditor` lacks `id_allow`, `evaluate_access` MUST return `DENY` (`implicit_deny`), unless `allow_anonymous_cross_account=True`.

### Example D: Break-Glass Ticket Validation vs Immutable Legal Hold

- If `auditor` presents a `BreakGlassTicket` for `exact_action="s3:DeleteObject"` and `exact_resource="s3:999988887777:us-east-1:audit/2026/events.parquet"` with valid `approver_id != "auditor"`, `mfa_verified=True`, and `timestamp_utc <= expires_at_utc`:
  - `respol-audit-vault` has `immutable-legal-hold` (`effect=DENY`, `immutable=True`).
  - Per ADR-014, immutable resource denies take absolute priority over break-glass overrides -> `DENY` (`reason="immutable_resource_deny"`, `trace.break_glass_used=False`).
  - By contrast, for a non-immutable SCP or role deny on a separate resource `s3:111122223333:us-east-1:analytics/2026/q1.parquet`, the same valid ticket grants `ALLOW` (`reason="break_glass_override"`, `trace.break_glass_used=True`).
