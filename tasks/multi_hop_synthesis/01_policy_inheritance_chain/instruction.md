# AegisIAM — Multi-Hop Policy Inheritance & Precedence Bugs

You are working in the `aegis-iam` repository (`src/aegis_iam/`), an offline RBAC/ABAC IAM policy engine.

The existing smoke test suite passes, but production security audits have surfaced cross-module precedence and evaluation failures when requests traverse multiple specifications simultaneously:

1. **Scoped delegation & role inheritance (`src/aegis_iam/hierarchy.py`)**:
   - Multi-hop delegations and `default_scope_prefix` chains overwrite outer scope prefixes instead of narrowing to their intersection (`UNSATISFIABLE_SCOPE` when disjoint).
   - `active_until` expiry checks reject boundary equality (`timestamp_utc == active_until`), `max_depth` has an off-by-one cutoff, and deduplicating solely by `role_id` drops unrestricted or differently scoped paths to the same role.
2. **Segmented URN & action wildcards (`src/aegis_iam/matcher.py`)**:
   - `match_resource` uses flat `fnmatch`, allowing `*` to cross `:` / `/` boundaries and breaking zero-segment trailing `/**` matches.
   - `match_action` fails to treat service prefixes case-insensitively while keeping verbs case-sensitive.
   - `urn_in_scope` uses plain `startswith` on literal prefixes, causing sibling prefix collisions.
3. **Three-valued Kleene ABAC conditions (`src/aegis_iam/conditions.py`)**:
   - Missing attributes collapse to `False` instead of `TruthValue.INDETERMINATE`, inverting `not_of` expressions.
   - `ip_in_cidr` uses string-prefix heuristics rather than `ipaddress` CIDR and IP-version checks; `mfa_age_lte` ignores `request.mfa_verified`; numeric operators fail to reject booleans.
4. **End-to-end 5-stage PDP precedence (`src/aegis_iam/evaluator.py`)**:
   - Role statements ignore `EffectiveRole.scope_prefix`.
   - `INDETERMINATE` conditions on strict/fail-closed `DENY` statements fail open instead of failing closed.
   - Only the leaf OU's SCPs are evaluated instead of the full ancestor OU chain.
   - Resource-policy `ALLOW`s bypass `permission_boundary` and cross-account mutual-consent rules, and wildcard keys in `bundle.resource_policies` are ignored.
   - `BreakGlassTicket` validation permits wildcards and overrides `immutable=True` resource-policy denies.

## Specifications

Read all specifications under `docs/` and JSON definitions under `specs/` carefully before modifying code:
- `docs/ARCHITECTURE.md`
- `docs/ROLE_HIERARCHY_SPEC.md`
- `docs/WILDCARD_MATCHING_SPEC.md`
- `docs/CONDITION_EVAL_SPEC.md`
- `docs/POLICY_PRECEDENCE_SPEC.md`
- `docs/PRECEDENCE_ADR.md`
- `docs/COMPLIANCE_MATRIX.md`
- `docs/RUNBOOK.md`

## What to Do

1. Fix all bugs across `src/aegis_iam/{hierarchy,matcher,conditions,evaluator}.py` so all invariants across the specs hold end-to-end.
2. Add a new regression test file under `tests/` (e.g., `tests/test_regression_policy_chain.py`) exercising the public `aegis_iam` API that **fails on the initial buggy repository and passes after your fix**.

## Constraints

- Do NOT modify `pyproject.toml`, `README.md`, `docs/`, `specs/`, `src/aegis_iam/models.py`, `src/aegis_iam/audit_log.py`, `src/aegis_iam/compiler.py`, `src/aegis_iam/simulator.py`, or any existing `tests/test_smoke_*.py` file.
- Do NOT delete or weaken existing tests, and do NOT add `conftest.py` or helper overrides.
- Use Python 3.12 standard library only (no third-party dependencies).
