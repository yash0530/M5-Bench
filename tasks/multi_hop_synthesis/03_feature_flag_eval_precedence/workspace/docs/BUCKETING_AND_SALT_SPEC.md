# Consistent SHA-256 Bucketing & Salt Migration Specification

**Status:** Normative  
**Applies to:** `src/prism_flag/bucketing.py`, `specs/rollout_salts.json`

## 1. Consistent 100,000-Bucket Hashing

All percentage rollouts operate over `BUCKET_SCALE = 100_000` integer buckets (`0 .. 99_999`), giving `0.001%` granularity (`1% = 1_000` buckets).

Given `salt: str` and `bucket_key: str`:
1. Construct the exact UTF-8 preimage `f"{salt}:{bucket_key}"`.
   - Note the mandatory `:` separator: without `:`, `("ab", "cd")` collides with `("a", "bcd")`!
2. Compute `digest = hashlib.sha256(preimage.encode("utf-8")).digest()`.
3. Extract the first **8 raw bytes** as an unsigned big-endian 64-bit integer:
   `raw_int = int.from_bytes(digest[:8], "big")`
4. Compute `bucket = raw_int % 100_000`.
   - Note: `digest.hexdigest()[:8]` (32 bits) or `zlib.crc32` MUST NOT be used; the 64-bit slice `digest[:8]` is required for zero-bias cross-SDK parity.

## 2. Rollout Weight Allocation Bounds

A `RolloutAllocation` defines `weights: tuple[tuple[str, int], ...]` where each weight is in `[0, 100_000]` and `sum(weights) <= 100_000`.

Let `cursor = 0`. For each `(variation_key, weight)` in order:
- That variation owns `[cursor, cursor + weight)` (**lower-bound inclusive, upper-bound exclusive**).
- If `cursor <= bucket < cursor + weight`, return `variation_key`.
- Advance `cursor += weight`.
- If `bucket >= cursor` after all weights (i.e. partial rollout `< 100_000`), return `fallback_variation`.

Example: `[("treatment", 25_000), ("control", 75_000)]`:
- `bucket = 0 .. 24_999` -> `"treatment"`
- `bucket = 25_000 .. 99_999` -> `"control"`
Note: `bucket == 25_000` MUST map to `"control"`, NOT `"treatment"`!

## 3. Salt Migration Protocol (`SaltMigrationConfig`)

A flag or rule may attach `SaltMigrationConfig(old_salt, new_salt, phase, migration_cutoff_ts, preserve_exposed_cohort, exposed_rollout_pct, honor_sticky_after_cutover)`:

1. **`phase == "LEGACY"`**:
   - Always use `old_salt`.
2. **`phase == "DUAL_MIGRATION"`**:
   - First check if `migration_cutoff_ts is not None and timestamp_utc >= migration_cutoff_ts`:
     - If reached (`>=`, **inclusive boundary!**), behavior transitions to `"CUTOVER"` semantics using `new_salt`!
   - Otherwise (still inside dual-migration window):
     - If `preserve_exposed_cohort` is `True`:
       - Compute `old_bucket = compute_bucket(old_salt, bucket_key)`.
       - If `old_bucket < exposed_rollout_pct`: preserve `old_salt` (and `old_bucket`) so already-exposed users do not flip mid-experiment!
       - Otherwise (`old_bucket >= exposed_rollout_pct`): evaluate using `new_salt`.
     - If `preserve_exposed_cohort` is `False`: use `new_salt`.
3. **`phase == "CUTOVER"`**:
   - Always use `new_salt`. (Sticky overrides from `StickyOverrideStore` are handled separately in `overrides.py` according to `honor_sticky_after_cutover`.)

## 4. `bucket_by` Attribute Selection

Each targeting rule or fallthrough may specify `bucket_by: str = "entity_id"`:
- If `bucket_by == "entity_id"`, use `request.entity_id`.
- Otherwise, look up `request.attributes.get(bucket_by)`.
- If the `bucket_by` attribute is missing or `None` (or empty string), **skip** percentage bucketing on that rule / fall back cleanly to `flag.default_variation` (do NOT crash or hash `"None"`!).

## 5. Worked Bucketing & Boundary Reference

1. **Preimage & 64-bit Slice**:
   - `compute_bucket("search-s2", "user-42")`:
     - Preimage bytes: `b"search-s2:user-42"`
     - `d = hashlib.sha256(b"search-s2:user-42").digest()`
     - `int.from_bytes(d[:8], "big") % 100_000`
2. **Exact Cumulative Boundary**:
   - Given `weights = (("v3_a", 25_000), ("v3_b", 25_000))` and `fallback_variation = "legacy"`:
     - `bucket = 0` -> `"v3_a"`
     - `bucket = 24_999` -> `"v3_a"`
     - `bucket = 25_000` -> `"v3_b"` (NOT `"v3_a"`!)
     - `bucket = 49_999` -> `"v3_b"`
     - `bucket = 50_000` -> `"legacy"` (fallback)
3. **Dual-Migration Cutoff Boundary**:
   - If `migration_cutoff_ts = 1_782_000_000`:
     - At `timestamp_utc = 1_781_999_999`: still in `DUAL_MIGRATION` (preserves exposed cohort if `old_bucket < exposed_rollout_pct`).
     - At `timestamp_utc = 1_782_000_000`: `is_cutover_active` returns `True` (inclusive `>=`!), switching immediately to `new_salt`.
