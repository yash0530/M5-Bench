# Override Store & Flag Evaluation Precedence Specification

**Status:** Normative  
**Applies to:** `src/prism_flag/overrides.py`, `src/prism_flag/evaluator.py`

## 1. Environment Isolation & Sticky Override Store

`StickyOverrideStore` persists `StickyOverride(environment, flag_key, entity_key, variation_key, expires_at_utc, pinned_salt_version)`.

1. **Composite Lookup Key**:
   - Overrides MUST be keyed by the 3-tuple `(environment, flag_key, entity_key)`!
   - An override written in `"staging"` MUST NEVER leak into `"prod"`.
2. **TTL Expiry Inclusivity**:
   - An override is active at `request.timestamp_utc` iff:
     `override.expires_at_utc is None` OR `request.timestamp_utc <= override.expires_at_utc` (**inclusive**!).
3. **Stale Variation Validation**:
   - Before honoring either a `force_override` or a `StickyOverride`, verify `override.variation_key in flag.variations`.
   - If the overridden variation key was removed from `flag.variations`, ignore the stale override and fall through to normal targeting!
4. **Salt Cutover Interaction (`honor_sticky_after_cutover`)**:
   - If `flag.salt_migration` is in `"CUTOVER"` (either `phase == "CUTOVER"` or `timestamp_utc >= migration_cutoff_ts` during `"DUAL_MIGRATION"`) AND `flag.salt_migration.honor_sticky_after_cutover is False`:
     - Ignore persistent `StickyOverride`s whose `pinned_salt_version != flag.salt_migration.new_salt` (unless `pinned_salt_version is None` is explicitly forced). Request-level `force_overrides` still apply.

## 2. Full 8-Stage Flag Evaluation Precedence Order

For `evaluate_flag(flag_key, request, catalog, sticky_store)`:

1. **Unknown Flag**: If `flag_key` not in `catalog.flags`, raise `UnknownFlagError`.
2. **Kill-Switch (`not flag.enabled`)**:
   - Immediately return `flag.off_variation` (`reason="flag_disabled"`).
   - Overrides (both `force_overrides` and `StickyOverrideStore`) and targeting rules MUST NOT bypass a disabled kill-switch!
3. **Prerequisite DAG Gate**:
   - Every `FlagPrerequisite(flag_key=p_key, required_variation=p_var)` in `flag.prerequisites` must evaluate recursively in the same `(environment, entity_id, attributes, timestamp_utc, sticky_store)` context to `p_var`.
   - If any prerequisite evaluates to a different variation, immediately return `flag.off_variation` (`reason="prerequisite_failed"`).
   - If a prerequisite cycle is detected (see `docs/TARGETING_ADR.md`), immediately return `flag.off_variation` (`reason="prerequisite_cycle_fallback"`).
   - Prerequisites take priority over `force_overrides`, `StickyOverrideStore`, and `individual_targets`!
4. **Request-Level `force_overrides`**:
   - If `flag_key in request.force_overrides` and the variation exists in `flag.variations`, return it (`reason="force_override"`).
5. **Persistent `StickyOverrideStore`**:
   - Look up `(request.environment, flag_key, request.entity_id)` in `sticky_store`. If active (non-expired, valid variation, and not invalidated by `honor_sticky_after_cutover=False`), return it (`reason="sticky_override"`).
6. **Individual Targets (`flag.individual_targets`)**:
   - Map `entity_id -> variation_key` (if present and valid in `flag.variations`, return `reason="individual_target"`).
7. **Ordered Targeting Rules (`flag.targeting_rules`)**:
   - Evaluate rules in listed order; the first rule whose `segment_ids` (all listed segments match) and `predicates` match wins.
   - A winning rule either selects a fixed `variation_key` OR evaluates a `RolloutAllocation` via `bucketing.py` using `rule.bucket_by` (`reason="rule_match"`).
8. **Fallthrough Rollout / Default Variation**:
   - Evaluate `flag.fallthrough_rollout` via `bucketing.py` (`reason="fallthrough_rollout"`), or return `flag.default_variation` (`reason="default_variation"`).

## 3. Sticky Write-Back Guard

If `catalog.auto_persist_sticky` is `True` (and `sticky_store` is writable), a decision may persist a sticky record **ONLY** when evaluation reached Stage 7 (`rule_match`) or Stage 8 (`fallthrough_rollout`) on an enabled flag whose prerequisites passed. Never persist `off_variation` from Stage 2 (`flag_disabled`) or Stage 3 (`prerequisite_failed`) into `StickyOverrideStore`!

## 4. Worked Environment Isolation & Stale Variation Scenarios

1. **Environment Isolation**:
   - `store.put(StickyOverride("staging", "flag_checkout_v3", "usr-1", "v3_b"))`
   - Evaluating `flag_checkout_v3` for `"usr-1"` in `environment="prod"` MUST NOT match the `"staging"` override!
2. **Stale Variation Eviction**:
   - Suppose `store` contains `StickyOverride("prod", "flag_checkout_v3", "usr-1", "v3_beta_old")`, where `"v3_beta_old"` was later removed from `flag_checkout_v3.variations = ("legacy", "v3_a", "v3_b")`.
   - `store.get(...)` MUST return `None`, allowing evaluation to fall through cleanly to Stages 6–8 instead of returning a dead variation key!
3. **Inclusive Expiry Boundary**:
   - `StickyOverride(..., expires_at_utc=1_700_005_000)` evaluated at `timestamp_utc=1_700_005_000` is **active** (`<=`); at `1_700_005_001` it is expired and ignored.
