# AegisIAM Production Triage Runbook

This runbook documents the diagnostic procedure for authorization incidents where a decision (`ALLOW` vs `DENY`) disagrees with expectations across multiple accounts, delegated roles, or ABAC attributes.

## 1. Inspecting Evaluation Traces

Always begin by calling `simulator.explain_decision(request, bundle)` and checking:

1. **`effective_roles`**: Verify each `(role_id, depth, scope_prefix, via_path)` tuple.
   - If a role was reached via a `DelegationGrant` (`via_path` begins with `"delegation:<id>"`), check `scope_prefix` against `docs/ROLE_HIERARCHY_SPEC.md` §3.
   - If a principal holds BOTH a direct unrestricted path AND a delegated scoped path to the same role, the unrestricted path must remain intact rather than being shadowed by the scoped path.
2. **`ou_chain`**: Verify the full path from `ou-root` down to the account's OU.
   - Every OU in `ou_chain` that defines `scp_ids` participates independently in Stage 3 (denies) and Stage 4 (allow intersection).
3. **`matched_statements`**: Inspect `condition_truth` and `layer`.
   - Any `INDETERMINATE` truth value on a `DENY` statement with `strict_deny=True` (or `bundle.abac_fail_closed_deny=True`) must appear in `matched_statements` and enforce `explicit_deny`.
4. **`break_glass_used` and `rejected_break_glass_reason`**:
   - If `break_glass_used` is `True`, confirm no `immutable=True` resource-policy DENY matched the request (per `docs/PRECEDENCE_ADR.md`).

## 2. Common Multi-Hop Failure Signatures

| Symptom | Likely Root Cause | Spec Reference |
|---|---|---|
| Delegated role accesses sibling account or sibling prefix | Scope narrowing overwritten by inner role, or `evaluator` skipping `scope_prefix` check | `ROLE_HIERARCHY_SPEC.md` §3–4 |
| `not_of(ip_in_cidr)` passes when `source_ip` is absent | Missing attribute collapsed to `False` instead of `INDETERMINATE` | `CONDITION_EVAL_SPEC.md` §3 |
| `s3:111:*:bucket` matches `s3:111:us-east-1:bucket/a/b` | `fnmatch` used across `:` and `/` segment delimiters | `WILDCARD_MATCHING_SPEC.md` §1.2–1.3 |
| Account under `ou-prod` violates `ou-root` SCP allowlist | Only leaf OU SCPs checked instead of full ancestor chain | `POLICY_PRECEDENCE_SPEC.md` §3 Stage 4 |
| Bounded session writes to bucket via resource policy | Permission boundary only enforced for identity allow, not resource allow | `POLICY_PRECEDENCE_SPEC.md` §3 Stage 5 |
| Emergency ticket bypasses legal hold on S3 vault | Break-glass checked prior to `immutable=True` resource denies | `PRECEDENCE_ADR.md` §2 |
