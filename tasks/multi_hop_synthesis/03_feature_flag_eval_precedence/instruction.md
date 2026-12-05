# PrismFlag — Multi-Hop Targeting Precedence, Segment DAG & Salt Migration Bugs

You are working in the `prism-flag` repository (`src/prism_flag/`), a deterministic multi-environment feature-flag evaluation engine.

The existing smoke suite passes, but release audits uncovered cross-module precedence, hashing, and DAG bugs across four interacting layers:

1. **Consistent SHA-256 bucketing & salt migration (`src/prism_flag/bucketing.py`)**:
   - `compute_bucket` omits the `:` separator in `f"{salt}:{bucket_key}"` and hashes a 32-bit hex prefix instead of the 64-bit big-endian integer from `digest[:8]`.
   - `is_cutover_active` uses strict `>` instead of `>=` at `migration_cutoff_ts`; `resolve_effective_salt` ignores `preserve_exposed_cohort` during `DUAL_MIGRATION`.
   - `allocate_rollout` uses `<=` at the upper weight bound, overlapping boundary buckets.
2. **Segment DAG expansion & SemVer 2.0.0 (`src/prism_flag/segments.py`)**:
   - `evaluate_segment` checks `included_ids` before `exclude_segments` (letting explicit inclusions bypass segment exclusions) and tracks a shared `visited` set instead of an active DFS stack, falsely raising `SegmentCycleError` on valid diamond DAGs.
   - `compare_semver` performs lexicographical string comparison instead of SemVer 2.0.0 numeric + prerelease ordering.
3. **Environment-scoped sticky overrides (`src/prism_flag/overrides.py`)**:
   - `StickyOverrideStore` omits `environment` from its key, leaking overrides across environments; checks TTL with strict `<` instead of `<=`; and fails to validate stale `variation_key`s or `honor_sticky_after_cutover`.
4. **End-to-end 8-stage PDP precedence & prerequisite cycles (`src/prism_flag/evaluator.py`)**:
   - `force_overrides` and `StickyOverrideStore` are evaluated before `prerequisites` instead of after Stage 3.
   - Cyclic flag prerequisites trigger `RecursionError` instead of falling back cleanly to `off_variation` (`reason="prerequisite_cycle_fallback"`, `cycle_detected=True`).
   - Rollout rules use `request.entity_id` instead of `rule.bucket_by` (skipping rollout when `bucket_by` is missing).

## Specifications

Read all specifications under `docs/` and JSON catalogs under `specs/` before editing:
- `docs/ARCHITECTURE.md`
- `docs/BUCKETING_AND_SALT_SPEC.md`
- `docs/SEGMENT_DAG_SPEC.md`
- `docs/OVERRIDE_PRECEDENCE_SPEC.md`
- `docs/TARGETING_ADR.md`
- `docs/PREREQ_AND_CYCLE_SPEC.md`
- `docs/EXPERIMENT_COMPLIANCE_SPEC.md`
- `docs/SDK_CONTRACT_REFERENCE.md`
- `docs/EVALUATION_RUNBOOK.md`

## What to Do

1. Fix all bugs across `src/prism_flag/{bucketing,segments,overrides,evaluator}.py` to satisfy every specification invariant end-to-end.
2. Add a new regression test file under `tests/` (e.g., `tests/test_regression_flag_precedence.py`) exercising the public `prism_flag` API that **fails on the initial buggy repository and passes after your fix**.

## Constraints

- Do NOT modify `pyproject.toml`, `README.md`, `docs/`, `specs/`, protected modules (`models.py`, `telemetry.py`, `validator.py`, `simulator.py`, `audit_diff.py`, `snapshots.py`, `telemetry_exporter.py`), or any existing `tests/test_smoke_*.py` file.
- Do NOT delete or weaken existing tests, and do NOT add `conftest.py` or helper overrides.
- Use Python 3.12 standard library only.
