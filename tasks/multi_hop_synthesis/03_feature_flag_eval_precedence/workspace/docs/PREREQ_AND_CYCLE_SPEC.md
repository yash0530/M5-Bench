# Prerequisite DAG Resolution & Cycle Fallback Specification

**Status:** Normative  
**Applies to:** `src/prism_flag/evaluator.py`, `src/prism_flag/telemetry.py`

## 1. Multi-Hop Prerequisite Chains

A flag `F` may declare an ordered tuple `F.prerequisites: tuple[FlagPrerequisite, ...]`, evaluated strictly in listed order.

For each `FlagPrerequisite(flag_key=P, required_variation=V)`:
1. Recursively evaluate `P` in the **same** `FlagEvalRequest` (same `environment`, `entity_id`, `timestamp_utc`, `attributes`, `force_overrides`) and **same** `sticky_store`.
   - Crucially, `P` uses its own `enabled`, `prerequisites`, `targeting_rules`, `bucket_by`, `fallthrough_rollout`, and `salt_migration`.
2. Record `(P, p_decision.variation_key)` in `prereq_chain`.
3. If `p_decision.cycle_detected` is `True`:
   - Immediately abort evaluating `F` and return `F.off_variation` with `reason="prerequisite_cycle_fallback"` and `cycle_detected=True`!
4. If `p_decision.variation_key != V`:
   - Immediately abort evaluating `F` and return `F.off_variation` with `reason="prerequisite_failed"` and `cycle_detected=False`.

## 2. Active Stack Cycle Detection vs Diamond DAGs

Maintain `prereq_stack: set[str]` representing the **active recursion path** only (NOT a global visited set across sibling branches!):

```text
Valid Diamond DAG:
  flag_checkout_v3 -> flag_payments_grpc -> flag_core_auth
  flag_checkout_v3 -> flag_fraud_engine  -> flag_core_auth

Invalid Cycle:
  flag_x -> flag_y -> flag_x
```

- When entering `evaluate_flag(flag_key)`:
  - If `flag_key in prereq_stack`: return `(FlagEvalDecision(flag_key, flag.off_variation, "prerequisite_cycle_fallback", trace(..., cycle_detected=True)), True)` without recursing further!
  - Pass `prereq_stack | {flag_key}` (immutable union, NOT shared mutation!) into each child prerequisite call.
- That guarantees:
  1. Diamond prerequisites (`flag_core_auth` reached via two branches) both evaluate `flag_core_auth` cleanly without false cycle triggers.
  2. True cycles (`flag_x -> flag_y -> flag_x`) terminate in $O(|V|)$ depth without `RecursionError`, propagating `cycle_detected=True` and `reason="prerequisite_cycle_fallback"` back to the root flag!

## 3. Precedence Guarantee

Stage 2 (Kill-Switch) and Stage 3 (Prerequisite DAG Gate) MUST execute **before**:
- Stage 4 (`request.force_overrides`)
- Stage 5 (`StickyOverrideStore`)
- Stage 6 (`flag.individual_targets`)
- Stage 7 (`flag.targeting_rules`)
- Stage 8 (`flag.fallthrough_rollout` / `default_variation`)

Even if a user has a `force_override` or `StickyOverride` for `flag_checkout_v3 = "v3_a"`, if `flag_payments_grpc` is disabled or fails targeting, `flag_checkout_v3` MUST return `"legacy"` (`"prerequisite_failed"`).

## 4. `bucket_by` Isolation in Targeting Rules

When a targeting rule `R` has `R.rollout is not None`:
- Compute `bkey = _resolve_bucket_key(R.bucket_by, request)`.
- If `bkey is None` (e.g. `R.bucket_by == "org_id"` and `"org_id"` is missing/`None`/`""` in `request.attributes`):
  - Do NOT fall back to `request.entity_id`!
  - Skip `R`'s percentage rollout (or return `R.rollout.fallback_variation`? Let's be explicit: per `BUCKETING_AND_SALT_SPEC.md` §4, if `bucket_by` attribute is missing/empty on a rollout rule, skip percentage bucketing on that rule and fall through to subsequent rules / default variation; on `fallthrough_rollout`, fall back to `flag.default_variation`!).
