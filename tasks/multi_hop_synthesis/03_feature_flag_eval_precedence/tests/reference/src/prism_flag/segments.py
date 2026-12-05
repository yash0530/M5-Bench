"""Hierarchical segment DAG evaluation and SemVer 2.0.0 comparator."""
from __future__ import annotations

import re

from .errors import SegmentCycleError, UnknownSegmentError
from .models import FlagEvalRequest, SegmentDefinition, SegmentPredicate


_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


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
