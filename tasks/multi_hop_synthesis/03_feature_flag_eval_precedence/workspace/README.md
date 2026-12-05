# PrismFlag

**PrismFlag** is a deterministic feature-flag evaluation and experimentation engine. It evaluates multi-layer flag precedence across kill-switches, prerequisite flag DAGs, environment-scoped sticky override stores, hierarchical segment DAGs, consistent 64-bit SHA-256 bucketing, and zero-downtime salt migrations.

## Layout

```text
docs/
  ARCHITECTURE.md               5-stage flag evaluation pipeline & module contracts
  BUCKETING_AND_SALT_SPEC.md    64-bit SHA-256 bucketing, weight ranges, salt migration phases
  SEGMENT_DAG_SPEC.md           Segment precedence, exclude-wins, cycle detection, semver
  OVERRIDE_PRECEDENCE_SPEC.md   Kill-switch, prereq gate, force/sticky overrides, env isolation
  TARGETING_ADR.md              ADR-019: Prerequisite cycle safe-fallback & sticky write guards
  EVALUATION_RUNBOOK.md         Production rollout debugging and cohort-drift triage
specs/
  environments.json             Environment definitions and sticky-store isolation defaults
  rollout_salts.json            Reference salt migration schedules and cohort preservation rules
  segments.json                 Reference hierarchical customer & beta segment definitions
  flags_catalog.json            Reference multi-flag catalog with prerequisites & targeting rules
src/prism_flag/
  models.py                     [protected] Immutable flag, segment, override, and decision models
  errors.py                     Domain exceptions
  telemetry.py                  [protected] Deterministic evaluation exposure events & SHA-256 digest
  loader.py                     JSON spec & catalog loaders
  validator.py                  [protected] Static catalog & segment DAG linter
  simulator.py                  [protected] Cohort migration & A/B distribution simulator
  bucketing.py                  SHA-256 100k-bucket hashing & salt-migration resolver
  segments.py                   Hierarchical segment DAG evaluator & semver comparator
  overrides.py                  Environment-scoped sticky override store & TTL resolver
  evaluator.py                  Full precedence PDP with prerequisite DAG & cycle fallback
tests/
  test_smoke_bucketing.py       [protected] Basic consistent bucketing smoke tests
  test_smoke_segments.py        [protected] Basic segment rule & inclusion smoke tests
  test_smoke_overrides.py       [protected] Basic sticky override smoke tests
  test_smoke_evaluator.py       [protected] Happy-path flag evaluation & telemetry smoke tests
```

## Running Tests

```bash
pytest -q
```
