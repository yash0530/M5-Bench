# AegisIAM

**AegisIAM** is an offline-deterministic RBAC + ABAC policy evaluation library for multi-account cloud organizations. It resolves transitive role inheritance and scoped delegations, compiles resource and action wildcards, evaluates three-valued ABAC condition expressions, enforces Organization Service Control Policies (SCPs) and session permission boundaries, and produces tamper-evident evaluation audit records.

## Package Layout

```text
docs/
  ARCHITECTURE.md            High-level evaluation pipeline and module boundaries
  ROLE_HIERARCHY_SPEC.md     Role DAG traversal, delegation narrowing, cycle checks
  WILDCARD_MATCHING_SPEC.md  URN segment wildcards, specificity ranking, action casing
  CONDITION_EVAL_SPEC.md     Three-valued (Kleene) ABAC logic and fail-closed denies
  POLICY_PRECEDENCE_SPEC.md  Full 5-stage decision table, SCPs, boundaries, cross-account
  PRECEDENCE_ADR.md          ADR-014: Break-glass ticket exception & immutable denies
specs/
  roles_matrix.json          Canonical role catalog and default delegation depth limits
  condition_operators.json   Operator typing, null/missing handling, strict-deny defaults
  scp_org_tree.json          Reference organization OU hierarchy for smoke/integration use
src/aegis_iam/
  models.py                  Immutable request, policy, delegation, and decision dataclasses
  errors.py                  Domain exception hierarchy
  audit_log.py               Canonical evaluation trace & SHA-256 decision digest
  loader.py                  JSON spec and policy bundle loader
  hierarchy.py               Role DAG & scoped delegation resolver
  matcher.py                 Resource URN & action pattern matcher + specificity ranker
  conditions.py              Three-valued ABAC condition evaluator
  evaluator.py               End-to-end multi-layer policy decision point (PDP)
tests/
  test_smoke_hierarchy.py    Smoke tests for basic role inheritance
  test_smoke_matcher.py      Smoke tests for basic URN and action matching
  test_smoke_evaluator.py    Smoke tests for happy-path allow/deny evaluation
```

## Running Tests

```bash
pytest -q
```
