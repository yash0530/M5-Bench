# PrismFlag SDK Contract & Determinism Reference

This document specifies the deterministic invariants shared between server-side evaluation (`evaluator.py`), release-gate diffing (`audit_diff.py`), cohort simulation (`simulator.py`), and telemetry serialization (`telemetry.py`, `telemetry_exporter.py`).

## 1. Digest Canonicalization & Replayability

`telemetry.compute_evaluation_digest()` computes a SHA-256 hex digest over:
- `environment`, `flag_key`, `entity_id`, `timestamp_utc`
- `variation_key`, `reason`
- `matched_rule_id`, `salt_used`, `bucket`
- `prereq_chain` (ordered tuple of `(prereq_flag_key, evaluated_variation)` pairs)
- `cycle_detected`

Because `prereq_chain` is ordered by the prerequisite evaluation sequence, `evaluator.py` MUST evaluate `flag.prerequisites` in exact declared order and short-circuit on the first failing or cyclic prerequisite.

## 2. Segment Predicate Semantics Reference

| Operator | Attribute Type | Missing/`None` Behavior | Matching Rule |
|---|---|---|---|
| `eq` / `neq` | Any scalar | `False` | Exact Python `==` / `!=` |
| `in_list` | Scalar | `False` | Membership in `expected` sequence |
| `not_in_list` | Scalar | `True` iff `allow_missing=True`, else `False` | Non-membership in `expected` |
| `contains` | `str` | `False` | `str(expected) in str(val)` |
| `regex_match` | `str` | `False` | `re.search(str(expected), str(val)) is not None` |
| `numeric_between` | `int \| float` (not `bool`) | `False` | `low <= float(val) <= high` |
| `semver_gte` | `str` | `False` | SemVer 2.0.0 `compare_semver(val, expected) >= 0` |
| `semver_lt` | `str` | `False` | SemVer 2.0.0 `compare_semver(val, expected) < 0` |

## 3. Rollout Allocation Boundary Cases

1. **Zero-weight variations**: `("v_a", 0)` owns `[cursor, cursor)` (empty interval) and never matches any `bucket`.
2. **Partial rollouts**: If `weights = (("v_a", 15_000), ("v_b", 15_000))` (sum = `30_000 < 100_000`):
   - `0 <= bucket < 15_000` -> `"v_a"`
   - `15_000 <= bucket < 30_000` -> `"v_b"`
   - `30_000 <= bucket < 100_000` -> `allocation.fallback_variation`
3. **Missing `bucket_by` attribute**:
   - Suppose `TargetingRule` has `bucket_by="org_id"`, `rollout=RolloutAllocation(...)`, and `request.attributes` omits `"org_id"` (or sets `"org_id": None` / `""`).
   - `evaluator.py` MUST NOT substitute `request.entity_id`! Instead, it skips percentage bucketing on that rule and continues to the next rule / fallthrough / `default_variation`.
   - If `flag.fallthrough_rollout` also has a missing `fallthrough_bucket_by` attribute, `evaluator.py` returns `flag.default_variation` (`reason="default_variation"`).

## 4. Salt Migration Dual-Cohort Preservation Proof Sketch

During `DUAL_MIGRATION` (`timestamp_utc < migration_cutoff_ts` and `preserve_exposed_cohort=True`):
- Suppose `exposed_rollout_pct = 20_000` (the 20% cohort previously exposed under `old_salt`).
- An entity whose `compute_bucket(old_salt, key) < 20_000` stays on `(old_salt, old_bucket)` so its variation (`[0, 20_000)`) cannot jump to control or another arm when `new_salt` is introduced.
- An entity whose `compute_bucket(old_salt, key) >= 20_000` evaluates under `(new_salt, compute_bucket(new_salt, key))`.
- Once `timestamp_utc >= migration_cutoff_ts` (inclusive), all traffic moves to `new_salt`.

## 5. End-to-End 5-Hop Evaluation Checklist

When verifying a request `(env, flag_key, entity_id, ts, attrs)` through `evaluate_flag()`:
1. **Flag Lookup & Kill-Switch**: `flag.enabled == False` immediately returns `flag.off_variation` (`"flag_disabled"`) with no sticky write-back.
2. **Prerequisite DAG**: Traverse `flag.prerequisites` recursively with `prereq_stack | {flag_key}`.
   - If `flag_key in prereq_stack` -> `(off_variation, "prerequisite_cycle_fallback", cycle_detected=True)`.
   - If any child returns `cycle_detected=True` -> propagate `("prerequisite_cycle_fallback", cycle_detected=True)`.
   - If any child variation `!= prereq.required_variation` -> `(off_variation, "prerequisite_failed")`.
3. **Overrides**:
   - Check `request.force_overrides[flag_key]` (only if in `flag.variations`).
   - Check `StickyOverrideStore.get(environment, flag, entity_id, timestamp_utc, cutover_active=...)`:
     - Must match `(environment, flag_key, entity_id)`.
     - Must be non-expired (`expires_at_utc is None or timestamp_utc <= expires_at_utc`).
     - Must have `variation_key in flag.variations`.
     - If `cutover_active and not flag.salt_migration.honor_sticky_after_cutover`, must have `pinned_salt_version == flag.salt_migration.new_salt`.
4. **Targeting & Segments**:
   - Check `individual_targets` (`variation in flag.variations`).
   - Evaluate `targeting_rules` sequentially:
     - `evaluate_segment` checks `excluded_ids`, then `exclude_segments`, then `included_ids`, then `include_segments` + `rules`, using `active_stack | {segment_id}` so diamond DAGs succeed and cycles raise `SegmentCycleError`.
     - `semver_gte` / `semver_lt` parse `(major, minor, patch, prerelease_tuple)` per SemVer 2.0.0.
     - Rollouts resolve `rule.bucket_by` (skipping rollout if missing/`None`/`""`) and call `resolve_effective_salt` + `allocate_rollout`.
5. **Fallthrough & Telemetry**:
   - Evaluate `fallthrough_rollout` using `fallthrough_bucket_by`, or return `default_variation`.
   - Persist sticky override ONLY when `auto_persist_sticky=True` and `reason in ("rule_match", "fallthrough_rollout")`.
   - Compute canonical `EvaluationTrace` and `digest` via `telemetry.compute_evaluation_digest()`.
