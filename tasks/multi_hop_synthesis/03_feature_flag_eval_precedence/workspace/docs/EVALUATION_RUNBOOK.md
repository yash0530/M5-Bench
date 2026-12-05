# PrismFlag Evaluation & Salt Migration Runbook

This runbook provides worked multi-hop evaluation traces and diagnostics for rollout anomalies.

## 1. Worked Multi-Hop Evaluation Trace

Suppose `catalog` has:
- `flag_checkout_v3` (`enabled=True`, `off_variation="legacy"`, `prerequisites=[FlagPrerequisite("flag_payments_grpc", "enabled")]`)
- `flag_payments_grpc` (`enabled=True`, `off_variation="disabled"`, `targeting_rules=[Rule(segment_ids=["beta-enterprise"], variation="enabled")]`)
- Segment `beta-enterprise`: `include_segments=["enterprise-tier"]`, `exclude_segments=["sanctioned-orgs"]`, `rules=[semver_gte("app_version", "2.10.0")]`.

### Case 1: `app_version = "2.2.0"` vs `"2.10.0"`
- Under lexicographical string comparison (buggy), `"2.10.0" < "2.2.0"`, rejecting a valid `2.10.0` client!
- Under SemVer 2.0.0 tuple comparison, `(2, 10, 0) >= (2, 10, 0)` -> `True`.

### Case 2: User in `included_ids` AND in `exclude_segments`
- Even if `entity_id` is listed in `beta-enterprise.included_ids`, if the entity matches `sanctioned-orgs` (`exclude_segments`), `evaluate_segment` MUST return `False`.
- Because `beta-enterprise` fails, `flag_payments_grpc` returns `"disabled"`.
- Because `flag_payments_grpc != "enabled"`, `flag_checkout_v3` fails its prerequisite gate at Stage 3 and returns `"legacy"` (`reason="prerequisite_failed"`), **even if** the user had a `StickyOverride` or `force_override` for `flag_checkout_v3 = "v3"`!

### Case 3: Dual-Migration Salt Window + `bucket_by="org_id"`
- `flag_checkout_v3` has `SaltMigrationConfig(old_salt="checkout-s1", new_salt="checkout-s2", phase="DUAL_MIGRATION", migration_cutoff_ts=1_700_010_000, preserve_exposed_cohort=True, exposed_rollout_pct=20_000, honor_sticky_after_cutover=False)`.
- Rule uses `bucket_by="org_id"`.
- At `ts = 1_700_005_000` (`< cutoff`), `bucketing` hashes `"checkout-s1:<org_id>"`. If `old_bucket < 20_000`, the org keeps `"checkout-s1"` so its experiment assignment remains stable.
- At `ts = 1_700_010_000` (`== cutoff`, inclusive!), `bucketing` switches to `"checkout-s2"`, and `overrides.py` ignores stale `StickyOverride`s pinned to `"checkout-s1"` because `honor_sticky_after_cutover=False`.

## 2. Quick Triage Checklist

| Symptom | Check Module | Spec Reference |
|---|---|---|
| Cohort proportions drift at `25_000` or `50_000` boundary | `bucketing.py` | `BUCKETING_AND_SALT_SPEC.md` §1–2 |
| Users flip cohorts mid-migration despite `preserve_exposed_cohort` | `bucketing.py` | `BUCKETING_AND_SALT_SPEC.md` §3 |
| Diamond segment triggers false `SegmentCycleError` | `segments.py` | `SEGMENT_DAG_SPEC.md` §1 |
| Excluded segment member still enters beta via `included_ids` | `segments.py` | `SEGMENT_DAG_SPEC.md` §1 |
| Staging sticky override leaks into prod or survives expired TTL | `overrides.py` | `OVERRIDE_PRECEDENCE_SPEC.md` §1 |
| Sticky override bypasses failed prerequisite or `RecursionError` on prereq cycle | `evaluator.py` | `TARGETING_ADR.md` §1–2 |

## 3. Incident Postmortem Excerpts (Cross-Module Patterns)

1. **Incident FLAG-412 (`bucket_by` fallback collision)**:
   - A mobile rule targeted `canary-mobile` with `bucket_by="org_id"`. Requests from unauthenticated anonymous users lacked `org_id`, yet `evaluator.py` silently fell back to `request.entity_id`, enrolling anonymous sessions into an organization-level A/B test. Fix: always resolve `rule.bucket_by` via `_resolve_bucket_key` and skip percentage allocation when `None`.
2. **Incident FLAG-419 (Cross-environment sticky leakage)**:
   - QA pinned `"usr-smoke-1"` to `"v3_b"` in `"staging"` via `StickyOverrideStore.put(...)`. Because `StickyOverrideStore` keyed records without `environment`, `"prod"` requests for `"usr-smoke-1"` received `"v3_b"` despite `"prod"` having the flag gated by a rollout.
3. **Incident FLAG-425 (Cyclic prerequisite outage)**:
   - Mutual prerequisite `flag_a <-> flag_b` triggered `RecursionError` across SDK workers. Under ADR-019, `evaluator.py` must detect `flag_key in prereq_stack` and return `flag.off_variation` (`reason="prerequisite_cycle_fallback"`, `cycle_detected=True`) without crashing.
