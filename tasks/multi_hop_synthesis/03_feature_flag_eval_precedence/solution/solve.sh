#!/usr/bin/env bash
# Oracle fix for PrismFlag multi-hop bucketing, segment DAG, overrides, and precedence bugs.
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path

Path("src/prism_flag/bucketing.py").write_text(
    '''"""Consistent SHA-256 bucketing and salt-migration resolution."""
from __future__ import annotations

import hashlib

from .errors import InvalidRolloutError
from .models import BUCKET_SCALE, RolloutAllocation, SaltMigrationConfig


def compute_bucket(salt: str, bucket_key: str) -> int:
    """Compute a deterministic bucket in [0, 99_999] from SHA-256(f'{salt}:{bucket_key}')."""
    if not salt or not bucket_key:
        raise InvalidRolloutError("salt and bucket_key must be non-empty")
    digest = hashlib.sha256(f"{salt}:{bucket_key}".encode("utf-8")).digest()
    raw_int = int.from_bytes(digest[:8], "big")
    return raw_int % BUCKET_SCALE


def is_cutover_active(cfg: SaltMigrationConfig | None, timestamp_utc: int) -> bool:
    """Return True if salt migration is effectively in CUTOVER mode at timestamp_utc."""
    if cfg is None:
        return False
    if cfg.phase == "CUTOVER":
        return True
    if cfg.phase == "DUAL_MIGRATION" and cfg.migration_cutoff_ts is not None:
        return timestamp_utc >= cfg.migration_cutoff_ts
    return False


def resolve_effective_salt(
    default_salt: str,
    bucket_key: str,
    cfg: SaltMigrationConfig | None,
    timestamp_utc: int,
) -> tuple[str, int]:
    """Resolve (salt_used, bucket) under SaltMigrationConfig."""
    if cfg is None:
        return default_salt, compute_bucket(default_salt, bucket_key)

    if cfg.phase == "LEGACY":
        return cfg.old_salt, compute_bucket(cfg.old_salt, bucket_key)

    if is_cutover_active(cfg, timestamp_utc):
        return cfg.new_salt, compute_bucket(cfg.new_salt, bucket_key)

    if cfg.preserve_exposed_cohort:
        old_bucket = compute_bucket(cfg.old_salt, bucket_key)
        if old_bucket < cfg.exposed_rollout_pct:
            return cfg.old_salt, old_bucket

    return cfg.new_salt, compute_bucket(cfg.new_salt, bucket_key)


def allocate_rollout(allocation: RolloutAllocation, bucket: int) -> str:
    """Select variation for `bucket` from cumulative [start, end) weight ranges."""
    cursor = 0
    for variation_key, weight in allocation.weights:
        end = cursor + weight
        if cursor <= bucket < end:
            return variation_key
        cursor = end
    return allocation.fallback_variation
''',
    encoding="utf-8",
)

Path("src/prism_flag/segments.py").write_text(
    '''"""Hierarchical segment DAG evaluation and SemVer 2.0.0 comparator."""
from __future__ import annotations

import re

from .errors import SegmentCycleError, UnknownSegmentError
from .models import FlagEvalRequest, SegmentDefinition, SegmentPredicate


_SEMVER_RE = re.compile(r"^(\\d+)\\.(\\d+)\\.(\\d+)(?:-([0-9A-Za-z.-]+))?(?:\\+[0-9A-Za-z.-]+)?$")


def _parse_semver(raw: str) -> tuple[int, int, int, tuple[str, ...]] | None:
    m = _SEMVER_RE.match(raw.strip())
    if not m:
        return None
    pre = tuple(m.group(4).split(".")) if m.group(4) else ()
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), pre


def compare_semver(a: str, b: str) -> int | None:
    """Compare two SemVer 2.0.0 strings: -1 if a < b, 0 if a == b, 1 if a > b, None if invalid."""
    pa = _parse_semver(a)
    pb = _parse_semver(b)
    if pa is None or pb is None:
        return None

    core_a = pa[:3]
    core_b = pb[:3]
    if core_a != core_b:
        return -1 if core_a < core_b else 1

    pre_a, pre_b = pa[3], pb[3]
    if not pre_a and not pre_b:
        return 0
    if not pre_a and pre_b:
        return 1
    if pre_a and not pre_b:
        return -1

    for xa, xb in zip(pre_a, pre_b):
        if xa == xb:
            continue
        da, db = xa.isdigit(), xb.isdigit()
        if da and db:
            ia, ib = int(xa), int(xb)
            if ia != ib:
                return -1 if ia < ib else 1
        elif da != db:
            return -1 if da else 1
        else:
            return -1 if xa < xb else 1

    if len(pre_a) == len(pre_b):
        return 0
    return -1 if len(pre_a) < len(pre_b) else 1


def evaluate_predicate(pred: SegmentPredicate, request: FlagEvalRequest) -> bool:
    """Evaluate a single SegmentPredicate against request attributes."""
    val = request.attributes.get(pred.attribute)
    if val is None:
        return True if (pred.op == "not_in_list" and pred.allow_missing) else False

    op = pred.op
    expected = pred.value

    if op == "eq":
        return val == expected
    if op == "neq":
        return val != expected
    if op == "in_list":
        return val in (expected or ())
    if op == "not_in_list":
        return val not in (expected or ())
    if op == "contains":
        return str(expected) in str(val)
    if op == "regex_match":
        return re.search(str(expected), str(val)) is not None
    if op == "numeric_between":
        if isinstance(val, bool):
            return False
        try:
            low, high = float(expected[0]), float(expected[1])
            return low <= float(val) <= high
        except (TypeError, ValueError, IndexError):
            return False
    if op == "semver_gte":
        cmp = compare_semver(str(val), str(expected))
        return cmp is not None and cmp >= 0
    if op == "semver_lt":
        cmp = compare_semver(str(val), str(expected))
        return cmp is not None and cmp < 0
    return False


def evaluate_segment(
    segment_id: str,
    request: FlagEvalRequest,
    segments: dict[str, SegmentDefinition],
    _active_stack: set[str] | None = None,
) -> bool:
    """Evaluate segment membership with DAG expansion and exclusion precedence."""
    if segment_id not in segments:
        raise UnknownSegmentError(f"unknown segment: {segment_id!r}")

    stack = _active_stack if _active_stack is not None else set()
    if segment_id in stack:
        raise SegmentCycleError(f"segment cycle detected at {segment_id!r}")

    next_stack = stack | {segment_id}
    seg = segments[segment_id]

    if request.entity_id in seg.excluded_ids:
        return False

    for ex_seg in seg.exclude_segments:
        if evaluate_segment(ex_seg, request, segments, next_stack):
            return False

    if request.entity_id in seg.included_ids:
        return True

    inc_ok = True
    if seg.include_segments:
        if seg.include_mode == "ALL":
            inc_ok = all(evaluate_segment(s, request, segments, next_stack) for s in seg.include_segments)
        else:
            inc_ok = any(evaluate_segment(s, request, segments, next_stack) for s in seg.include_segments)

    rules_ok = True
    if seg.rules:
        rules_ok = any(
            all(evaluate_predicate(p, request) for p in rule.predicates)
            for rule in seg.rules
        )

    if not seg.include_segments and not seg.rules:
        return False

    return inc_ok and rules_ok
''',
    encoding="utf-8",
)

Path("src/prism_flag/overrides.py").write_text(
    '''"""Environment-scoped sticky override store and TTL resolution."""
from __future__ import annotations

from .models import FlagDefinition, StickyOverride


class StickyOverrideStore:
    """In-memory environment-isolated sticky override registry."""

    def __init__(self, initial: tuple[StickyOverride, ...] = ()) -> None:
        self._records: dict[tuple[str, str, str], StickyOverride] = {}
        for rec in initial:
            self.put(rec)

    def put(self, override: StickyOverride) -> None:
        key = (override.environment, override.flag_key, override.entity_key)
        self._records[key] = override

    def get(
        self,
        environment: str,
        flag: FlagDefinition,
        entity_key: str,
        timestamp_utc: int,
        *,
        cutover_active: bool = False,
    ) -> StickyOverride | None:
        """Return an active, valid StickyOverride or None."""
        rec = self._records.get((environment, flag.flag_key, entity_key))
        if rec is None:
            return None
        if rec.expires_at_utc is not None and timestamp_utc > rec.expires_at_utc:
            return None
        if rec.variation_key not in flag.variations:
            return None
        if (
            cutover_active
            and flag.salt_migration is not None
            and not flag.salt_migration.honor_sticky_after_cutover
            and rec.pinned_salt_version != flag.salt_migration.new_salt
        ):
            return None
        return rec

    def all_records(self) -> tuple[StickyOverride, ...]:
        return tuple(self._records.values())
''',
    encoding="utf-8",
)

Path("src/prism_flag/evaluator.py").write_text(
    '''"""Full-precedence feature flag evaluator with prerequisite DAG and cycle fallback."""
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
''',
    encoding="utf-8",
)
PYEOF

cat > tests/test_regression_flag_precedence.py <<'PYEOF'
"""Regression tests for PrismFlag multi-hop bucketing, segment DAG, and precedence."""
import hashlib
from pathlib import Path

from prism_flag import (
    BUCKET_SCALE,
    FlagCatalog,
    FlagDefinition,
    FlagEvalRequest,
    FlagPrerequisite,
    RolloutAllocation,
    StickyOverride,
    StickyOverrideStore,
    compare_semver,
    compute_bucket,
    evaluate_flag,
    evaluate_segment,
    load_catalog,
    load_segments,
)

SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_bucketing_segment_dag_and_semver_regression():
    digest = hashlib.sha256(b"s:u1").digest()
    assert compute_bucket("s", "u1") == int.from_bytes(digest[:8], "big") % BUCKET_SCALE
    assert compare_semver("1.10.0", "1.2.0") == 1

    segments = load_segments(SPECS_DIR / "segments.json")
    req = FlagEvalRequest(
        "prod",
        "usr-ent-1",
        1_700_000_000,
        attributes={"country": "US", "plan": "enterprise", "app_version": "2.10.0"},
    )
    assert evaluate_segment("beta-enterprise", req, segments) is True

    req_ex = FlagEvalRequest(
        "prod",
        "usr-beta-override",
        1_700_000_000,
        attributes={"country": "XX", "plan": "enterprise", "app_version": "3.0.0"},
    )
    assert evaluate_segment("beta-enterprise", req_ex, segments) is False


def test_prereq_beats_overrides_and_cycle_fallback():
    catalog = load_catalog(SPECS_DIR)
    store = StickyOverrideStore((StickyOverride("prod", "flag_checkout_v3", "usr-embargo-9", "v3_b"),))
    req = FlagEvalRequest(
        "prod",
        "usr-embargo-9",
        1_700_000_000,
        attributes={"country": "US", "plan": "enterprise", "app_version": "2.12.0"},
        force_overrides={"flag_checkout_v3": "v3_a"},
    )
    dec = evaluate_flag("flag_checkout_v3", req, catalog, store)
    assert dec.variation_key == "legacy"
    assert dec.reason == "prerequisite_failed"

    fa = FlagDefinition("fa", True, ("off", "on"), "off", "on", prerequisites=(FlagPrerequisite("fb", "on"),))
    fb = FlagDefinition("fb", True, ("off", "on"), "off", "on", prerequisites=(FlagPrerequisite("fa", "on"),))
    d_cyc = evaluate_flag("fa", FlagEvalRequest("prod", "u1", 100), FlagCatalog(flags={"fa": fa, "fb": fb}))
    assert d_cyc.variation_key == "off"
    assert d_cyc.reason == "prerequisite_cycle_fallback"
PYEOF
