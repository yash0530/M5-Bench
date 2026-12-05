# ADR-019: Prerequisite Cycle Safe-Fallback & Sticky Write Guards

- **Date:** 2026-08-02
- **Status:** Accepted
- **Owners:** Experimentation Platform & Edge SDK Team

## Context

In production flag catalogs, product teams occasionally introduce mutual prerequisites (`flag_checkout_v2` requires `flag_cart_v2`, while another team temporarily sets `flag_cart_v2` to require `flag_checkout_v2`) or misconfigure sticky experiment pins across staging and production.

## Decision

1. **Distinction Between Segment Cycles and Flag Prerequisite Cycles**:
   - **Segment cycles** (`segments.py`): Invalid structural configuration; `evaluate_segment()` MUST raise `SegmentCycleError` (never hit `RecursionError`).
   - **Flag prerequisite cycles** (`evaluator.py`): Production `evaluate_flag()` MUST degrade gracefully by catching/detecting the cycle along `prereq_stack` and returning `FlagEvalDecision` with `variation_key = flag.off_variation`, `reason = "prerequisite_cycle_fallback"`, and `cycle_detected = True` in `EvaluationTrace`.
   - Crucially, when `flag_A` depends on `flag_B` which depends on `flag_A`, evaluating `flag_A` MUST detect the cycle on the recursive `flag_A` entry, causing `flag_B` (and therefore `flag_A`) to fall back cleanly to `off_variation` with `reason = "prerequisite_cycle_fallback"`!
   - Diamond prerequisites (`flag_A -> flag_B -> flag_D` and `flag_A -> flag_C -> flag_D`) are **NOT** cycles and MUST evaluate cleanly without triggering fallback!

2. **Prerequisite Evaluation Must Precede Overrides**:
   - Even if a developer sets a `force_override` or `StickyOverride` for `flag_A = "on"`, if `flag_A` has prerequisite `flag_B == "on"` and `flag_B` evaluates to `"off"`, `flag_A` MUST return `flag_A.off_variation` (`"prerequisite_failed"`).

3. **Sticky Store Isolation & Non-Pollution**:
   - Sticky overrides are strictly scoped by `(environment, flag_key, entity_key)`.
   - Disabled flags and failed prerequisites MUST NOT write `off_variation` into `StickyOverrideStore`, otherwise re-enabling the prerequisite later leaves users stuck on `off_variation`!
