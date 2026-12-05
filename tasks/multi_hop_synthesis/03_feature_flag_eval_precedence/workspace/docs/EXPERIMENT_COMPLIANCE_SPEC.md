# Experimentation Compliance, SemVer 2.0.0 & Cohort Pinning Matrix

This specification supplements `BUCKETING_AND_SALT_SPEC.md`, `SEGMENT_DAG_SPEC.md`, and `OVERRIDE_PRECEDENCE_SPEC.md` with exact compliance edge cases required for production experimentation audits.

## 1. SemVer 2.0.0 Prerelease Precedence Reference

Per `SEGMENT_DAG_SPEC.md` §2, `compare_semver(a, b)` parses `MAJOR.MINOR.PATCH[-PRERELEASE][+BUILD]`:
- Build metadata (`+...`) is **ignored** in precedence (`"1.2.0+build.1"` == `"1.2.0+build.99"`).
- Major, minor, and patch are compared as base-10 **integers** (`"1.10.0" > "1.2.0"`).
- Any normal version has **higher** precedence than a prerelease of the same core (`"1.2.0" > "1.2.0-rc.9"`).
- Two prerelease tags split on `.` are compared component-by-component:
  1. Both numeric (ASCII digits only): compare as integers (`"1.0.0-alpha.2" < "1.0.0-alpha.10"`).
  2. One numeric, one alphanumeric: **numeric always has lower precedence** than non-numeric (`"1.0.0-1" < "1.0.0-alpha"`).
  3. Both alphanumeric: compare ASCII lexicographically (`"1.0.0-alpha" < "1.0.0-beta"`).
  4. If all compared identifiers are equal, a larger set of prerelease fields has higher precedence (`"1.0.0-alpha" < "1.0.0-alpha.1"`).

## 2. Salt Migration Decision Table

Let `old_b = compute_bucket(old_salt, key)` and `new_b = compute_bucket(new_salt, key)`:

| `phase` | `timestamp_utc` vs `cutoff` | `preserve_exposed_cohort` | `old_b < exposed_rollout_pct` | Effective `(salt, bucket)` |
|---|---|---|---|---|
| `LEGACY` | any | any | any | `(old_salt, old_b)` |
| `DUAL_MIGRATION` | `< cutoff` (or `cutoff is None`) | `True` | `True` | `(old_salt, old_b)` |
| `DUAL_MIGRATION` | `< cutoff` (or `cutoff is None`) | `True` | `False` | `(new_salt, new_b)` |
| `DUAL_MIGRATION` | `< cutoff` (or `cutoff is None`) | `False` | any | `(new_salt, new_b)` |
| `DUAL_MIGRATION` | `>= cutoff` | any | any | `(new_salt, new_b)` (cutover active) |
| `CUTOVER` | any | any | any | `(new_salt, new_b)` (cutover active) |

### 2.1 Sticky Override Interaction During Cutover

When `is_cutover_active(flag.salt_migration, request.timestamp_utc)` is `True`:
- If `flag.salt_migration.honor_sticky_after_cutover` is `True`: any non-expired `StickyOverride` in `(request.environment, flag_key, entity_id)` is still honored.
- If `flag.salt_migration.honor_sticky_after_cutover` is `False`:
  - A `StickyOverride` whose `pinned_salt_version` is `None` or differs from `flag.salt_migration.new_salt` MUST be ignored so the entity re-buckets under `new_salt`!
  - Only a `StickyOverride` already pinned to `new_salt` (or a request-scoped `force_override`) applies.

## 3. Sticky Write-Back Non-Pollution Matrix

| Stage Reached | `decision.reason` | `auto_persist_sticky=True` writes to store? |
|---|---|---|
| Stage 2 | `flag_disabled` | **NO** |
| Stage 3 | `prerequisite_failed` | **NO** |
| Stage 3 | `prerequisite_cycle_fallback` | **NO** |
| Stage 4 | `force_override` | **NO** |
| Stage 5 | `sticky_override` | **NO** (already persisted) |
| Stage 6 | `individual_target` | **NO** |
| Stage 7 | `rule_match` | **YES** (with `pinned_salt_version = trace.salt_used`) |
| Stage 8 | `fallthrough_rollout` | **YES** (with `pinned_salt_version = trace.salt_used`) |
| Stage 8 | `default_variation` | **NO** |

## 4. Worked Multi-Hop Salt + Segment + Prerequisite Integration Example

Consider `flag_ai_copilot` in `specs/flags_catalog.json`:
- Prerequisite: `flag_sso_enforced == "enforced"`.
- `flag_sso_enforced` has targeting rule `enterprise-sso` matching segment `enterprise-tier`.
- `enterprise-tier` excludes `sanctioned-orgs` (`excluded_ids`, `exclude_segments`) and requires `plan in ["enterprise", "strategic"]` (or `included_ids` like `"usr-vip-1"`).
- `flag_ai_copilot` has rule `beta-copilot-rollout` requiring segment `beta-enterprise` (diamond DAG over `enterprise-tier`, `us-eu-regions`, and `sanctioned-orgs`, plus `app_version >= "2.10.0"`), predicate `seat_count in [25, 10000]`, and `bucket_by = "org_id"` with rollout `assist: 70_000, autonomous: 30_000`.

Trace for `entity_id="usr-vip-1"` with `attributes={"country": "US", "plan": "enterprise", "app_version": "2.10.0-rc.1", "seat_count": 50, "org_id": "org-acme"}`:
1. `flag_sso_enforced` evaluates `enterprise-tier` -> `True` (`"usr-vip-1"` in `included_ids`, not in `sanctioned-orgs`) -> returns `"enforced"`.
2. `flag_ai_copilot` passes prerequisite gate (`("flag_sso_enforced", "enforced")`), checks overrides/individual targets (none), enters `beta-copilot-rollout`.
3. `beta-enterprise` checks `us-eu-regions` (`True`), `enterprise-tier` (`True`), `sanctioned-orgs` (`False` on both branches without false cycle error!), and `semver_gte("2.10.0-rc.1", "2.10.0")` -> **returns `False`** because prerelease `"2.10.0-rc.1" < "2.10.0"`!
4. Rule does not match -> `flag_ai_copilot` falls through to `default_variation = "off"`.
5. Changing `app_version` to `"2.10.0"` causes `beta-enterprise` to return `True`, `seat_count=50` matches `[25, 10000]`, and bucketing hashes `"flag_ai_copilot:org-acme"` (using `org_id`, NOT `usr-vip-1`!) to assign `"assist"` or `"autonomous"`.
