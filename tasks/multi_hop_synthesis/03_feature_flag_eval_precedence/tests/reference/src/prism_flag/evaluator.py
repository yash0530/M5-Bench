"""Full-precedence feature flag evaluator with prerequisite DAG and cycle fallback."""
from __future__ import annotations

from .bucketing import allocate_rollout, is_cutover_active, resolve_effective_salt
from .errors import UnknownFlagError
from .models import (
    EvaluationTrace,
    FlagCatalog,
    FlagDefinition,
    FlagEvalDecision,
    FlagEvalRequest,
    StickyOverride,
)
from .overrides import StickyOverrideStore
from .segments import evaluate_predicate, evaluate_segment
from .telemetry import compute_evaluation_digest


def _resolve_bucket_key(bucket_by: str, request: FlagEvalRequest) -> str | None:
    if bucket_by == "entity_id":
        return request.entity_id
    val = request.attributes.get(bucket_by)
    if val is None or val == "":
        return None
    return str(val)


def _evaluate_recursive(
    flag_key: str,
    request: FlagEvalRequest,
    catalog: FlagCatalog,
    sticky_store: StickyOverrideStore | None,
    prereq_stack: set[str],
) -> tuple[FlagEvalDecision, bool]:
    if flag_key not in catalog.flags:
        raise UnknownFlagError(f"unknown flag: {flag_key!r}")

    flag: FlagDefinition = catalog.flags[flag_key]
    cutover_active = is_cutover_active(flag.salt_migration, request.timestamp_utc)

    def _make_decision(
        variation_key: str,
        reason: str,
        *,
        matched_rule_id: str | None = None,
        salt_used: str | None = None,
        bucket: int | None = None,
        prereq_chain: tuple[tuple[str, str], ...] = (),
        cycle_detected: bool = False,
    ) -> FlagEvalDecision:
        trace = EvaluationTrace(
            flag_key=flag_key,
            environment=request.environment,
            reason=reason,
            matched_rule_id=matched_rule_id,
            salt_used=salt_used,
            bucket=bucket,
            prereq_chain=prereq_chain,
            cycle_detected=cycle_detected,
        )
        digest = compute_evaluation_digest(request, flag_key, variation_key, trace)
        return FlagEvalDecision(
            flag_key=flag_key,
            variation_key=variation_key,
            reason=reason,
            trace=trace,
            digest=digest,
        )

    if flag_key in prereq_stack:
        return _make_decision(
            flag.off_variation,
            "prerequisite_cycle_fallback",
            cycle_detected=True,
        ), True

    # Stage 2: Kill-switch
    if not flag.enabled:
        return _make_decision(flag.off_variation, "flag_disabled"), False

    # Stage 3: Prerequisite DAG gate
    next_stack = prereq_stack | {flag_key}
    prereq_results: list[tuple[str, str]] = []
    for prereq in flag.prerequisites:
        p_dec, p_cycle = _evaluate_recursive(
            prereq.flag_key,
            request,
            catalog,
            sticky_store,
            next_stack,
        )
        prereq_results.append((prereq.flag_key, p_dec.variation_key))
        if p_cycle or p_dec.trace.cycle_detected:
            return _make_decision(
                flag.off_variation,
                "prerequisite_cycle_fallback",
                prereq_chain=tuple(prereq_results),
                cycle_detected=True,
            ), True
        if p_dec.variation_key != prereq.required_variation:
            return _make_decision(
                flag.off_variation,
                "prerequisite_failed",
                prereq_chain=tuple(prereq_results),
            ), False

    prereq_tuple = tuple(prereq_results)

    # Stage 4: Request-level force_overrides
    if flag_key in request.force_overrides:
        forced = request.force_overrides[flag_key]
        if forced in flag.variations:
            return _make_decision(forced, "force_override", prereq_chain=prereq_tuple), False

    # Stage 5: Persistent environment-scoped StickyOverrideStore
    if sticky_store is not None:
        sticky = sticky_store.get(
            request.environment,
            flag,
            request.entity_id,
            request.timestamp_utc,
            cutover_active=cutover_active,
        )
        if sticky is not None:
            return _make_decision(sticky.variation_key, "sticky_override", prereq_chain=prereq_tuple), False

    # Stage 6: Individual targets
    if request.entity_id in flag.individual_targets:
        target_var = flag.individual_targets[request.entity_id]
        if target_var in flag.variations:
            return _make_decision(target_var, "individual_target", prereq_chain=prereq_tuple), False

    # Stage 7: Targeting rules
    for rule in flag.targeting_rules:
        segs_ok = all(evaluate_segment(sid, request, catalog.segments) for sid in rule.segment_ids)
        preds_ok = all(evaluate_predicate(p, request) for p in rule.predicates)
        if not (segs_ok and preds_ok):
            continue
        if rule.variation_key is not None:
            return _make_decision(
                rule.variation_key,
                "rule_match",
                matched_rule_id=rule.rule_id,
                prereq_chain=prereq_tuple,
            ), False
        if rule.rollout is not None:
            bkey = _resolve_bucket_key(rule.bucket_by, request)
            if bkey is None:
                continue
            salt_used, bucket = resolve_effective_salt(
                flag_key,
                bkey,
                flag.salt_migration,
                request.timestamp_utc,
            )
            chosen = allocate_rollout(rule.rollout, bucket)
            return _make_decision(
                chosen,
                "rule_match",
                matched_rule_id=rule.rule_id,
                salt_used=salt_used,
                bucket=bucket,
                prereq_chain=prereq_tuple,
            ), False

    # Stage 8: Fallthrough rollout / default variation
    if flag.fallthrough_rollout is not None:
        bkey = _resolve_bucket_key(flag.fallthrough_bucket_by, request)
        if bkey is not None:
            salt_used, bucket = resolve_effective_salt(
                flag_key,
                bkey,
                flag.salt_migration,
                request.timestamp_utc,
            )
            chosen = allocate_rollout(flag.fallthrough_rollout, bucket)
            return _make_decision(
                chosen,
                "fallthrough_rollout",
                salt_used=salt_used,
                bucket=bucket,
                prereq_chain=prereq_tuple,
            ), False

    return _make_decision(flag.default_variation, "default_variation", prereq_chain=prereq_tuple), False


def evaluate_flag(
    flag_key: str,
    request: FlagEvalRequest,
    catalog: FlagCatalog,
    sticky_store: StickyOverrideStore | None = None,
) -> FlagEvalDecision:
    """Evaluate a feature flag through the full 8-stage precedence pipeline."""
    decision, _ = _evaluate_recursive(flag_key, request, catalog, sticky_store, set())
    if (
        catalog.auto_persist_sticky
        and sticky_store is not None
        and decision.reason in ("rule_match", "fallthrough_rollout")
    ):
        sticky_store.put(
            StickyOverride(
                environment=request.environment,
                flag_key=flag_key,
                entity_key=request.entity_id,
                variation_key=decision.variation_key,
                pinned_salt_version=decision.trace.salt_used,
            )
        )
    return decision
