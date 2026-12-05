# PrismFlag Architecture

PrismFlag evaluates a `FlagEvalRequest` for `(environment, flag_key, entity_id, attributes, timestamp_utc)` through deterministic modules with strict separation of concerns.

## Evaluation Data Flow

```text
FlagEvalRequest
   │
   ├─► 1. evaluator.py     Check kill-switch (`flag.enabled`)
   │                       Evaluate prerequisite DAG (`FlagPrerequisite`s + cycle fallback)
   │
   ├─► 2. overrides.py     Check request-scoped `force_overrides`
   │                       Check environment-scoped `StickyOverrideStore` (TTL + valid variation)
   │
   ├─► 3. segments.py      Expand segment DAG (`excluded_ids`, `included_ids`, `exclude_segments`,
   │                       `include_segments`, attribute predicates + semver)
   │
   ├─► 4. bucketing.py     Resolve effective salt across `SaltMigrationConfig` phases
   │                       Hash `f"{salt}:{bucket_key}"` -> 64-bit SHA-256 mod 100,000
   │                       Select variation from `[start, end)` weight intervals
   │
   └─► 5. telemetry.py     Emit `ExposureEvent` with canonical SHA-256 `evaluation_digest`
```

## Protected Contracts

- **`models.py`**: Frozen dataclasses defining `FlagDefinition`, `SegmentDefinition`, `SaltMigrationConfig`, `StickyOverride`, `FlagEvalRequest`, and `FlagEvalDecision`.
- **`telemetry.py`**: Computes `evaluation_digest` over `(environment, flag_key, entity_id, variation_key, reason, salt_used, bucket, prereq_chain)`.
- **`validator.py`**, **`simulator.py`**, **`audit_diff.py`**, **`snapshots.py`**, **`telemetry_exporter.py`**: Static catalog lint, rollout-cohort drift simulator, pre-deploy diffing, catalog checksums, and NDJSON export helpers used by release pipelines; they consume `bucketing`, `segments`, `overrides`, and `evaluator` via public APIs.

## Cross-Module Invariant Map

| Invariant | Producer Module | Enforcing Consumer(s) |
|---|---|---|
| 64-bit SHA-256 `f"{salt}:{key}"` & `[start, end)` bounds | `bucketing.py` | `evaluator.py`, `simulator.py`, `telemetry_exporter.py` |
| Dual-migration cohort preservation & `>=` cutoff | `bucketing.py` | `overrides.py`, `evaluator.py` |
| Segment `exclude_segments` priority & active-stack cycles | `segments.py` | `evaluator.py`, `validator.py` |
| SemVer 2.0.0 numeric + prerelease tuple ordering | `segments.py` | `evaluator.py` |
| `(environment, flag_key, entity_key)` & variation validation | `overrides.py` | `evaluator.py`, `audit_diff.py` |
| Kill-switch & prerequisite DAG before overrides + cycle fallback | `evaluator.py` | `telemetry.py`, `simulator.py`, `audit_diff.py` |
| `bucket_by` attribute lookup & no-pollution sticky write guard | `evaluator.py` | `overrides.py`, `telemetry.py` |
