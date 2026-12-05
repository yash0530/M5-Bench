"""Three-valued ABAC condition evaluator."""
from __future__ import annotations

from typing import Any

from .errors import ConditionEvaluationError
from .models import RequestContext, TruthValue


def _eval_leaf(cond: dict[str, Any], request: RequestContext) -> TruthValue:
    op = cond.get("op")
    if not op:
        raise ConditionEvaluationError("condition leaf missing 'op'")
    key = cond.get("key")
    expected = cond.get("value")

    if op == "time_window_utc" and not key:
        actual: Any = request.timestamp_utc
    elif key == "timestamp_utc" and "timestamp_utc" not in request.attributes:
        actual = request.timestamp_utc
    else:
        if not key:
            raise ConditionEvaluationError(f"condition leaf for {op!r} missing 'key'")
        actual = request.attributes.get(key)

    if op == "attr_exists":
        exists = key in request.attributes and request.attributes[key] is not None
        want = bool(expected) if expected is not None else True
        return TruthValue.TRUE if (exists == want) else TruthValue.FALSE

    # BUG: collapses missing/None attribute to FALSE instead of INDETERMINATE!
    if actual is None:
        return TruthValue.FALSE

    if op == "string_equals":
        return TruthValue.TRUE if str(actual) == str(expected) else TruthValue.FALSE

    if op == "string_equals_ignore_case":
        return TruthValue.TRUE if str(actual).lower() == str(expected).lower() else TruthValue.FALSE

    if op == "numeric_lte":
        try:
            return TruthValue.TRUE if float(actual) <= float(expected) else TruthValue.FALSE
        except (TypeError, ValueError):
            return TruthValue.INDETERMINATE

    if op == "numeric_gte":
        try:
            return TruthValue.TRUE if float(actual) >= float(expected) else TruthValue.FALSE
        except (TypeError, ValueError):
            return TruthValue.INDETERMINATE

    if op == "ip_in_cidr":
        cidrs = [expected] if isinstance(expected, str) else list(expected or ())
        # BUG: string prefix heuristic instead of real ipaddress CIDR containment.
        s_actual = str(actual)
        for c in cidrs:
            prefix = str(c).split("/", 1)[0].rsplit(".", 1)[0]
            if prefix and s_actual.startswith(prefix):
                return TruthValue.TRUE
        return TruthValue.FALSE

    if op == "tag_subset":
        if not isinstance(actual, dict) or not isinstance(expected, dict):
            return TruthValue.INDETERMINATE
        ok = all(actual.get(k) == v for k, v in expected.items())
        return TruthValue.TRUE if ok else TruthValue.FALSE

    if op == "time_window_utc":
        if not isinstance(expected, dict) or "start" not in expected or "end" not in expected:
            raise ConditionEvaluationError("time_window_utc requires {'start', 'end'}")
        try:
            ts = int(actual)
            return TruthValue.TRUE if int(expected["start"]) <= ts <= int(expected["end"]) else TruthValue.FALSE
        except (TypeError, ValueError):
            return TruthValue.INDETERMINATE

    if op == "mfa_age_lte":
        try:
            age = int(actual)
            # BUG: forgets to verify request.mfa_verified is True!
            return TruthValue.TRUE if 0 <= age <= int(expected) else TruthValue.FALSE
        except (TypeError, ValueError):
            return TruthValue.INDETERMINATE

    raise ConditionEvaluationError(f"unsupported condition operator: {op!r}")


def evaluate_condition(condition: dict[str, Any] | None, request: RequestContext) -> TruthValue:
    """Evaluate a condition tree against RequestContext."""
    if condition is None:
        return TruthValue.TRUE

    if "all_of" in condition:
        items = condition["all_of"]
        if not isinstance(items, list):
            raise ConditionEvaluationError("'all_of' must be a list")
        vals = [evaluate_condition(sub, request) for sub in items]
        if TruthValue.FALSE in vals:
            return TruthValue.FALSE
        if all(v is TruthValue.TRUE for v in vals):
            return TruthValue.TRUE
        return TruthValue.INDETERMINATE

    if "any_of" in condition:
        items = condition["any_of"]
        if not isinstance(items, list):
            raise ConditionEvaluationError("'any_of' must be a list")
        vals = [evaluate_condition(sub, request) for sub in items]
        if TruthValue.TRUE in vals:
            return TruthValue.TRUE
        if all(v is TruthValue.FALSE for v in vals):
            return TruthValue.FALSE
        return TruthValue.INDETERMINATE

    if "not_of" in condition:
        sub = evaluate_condition(condition["not_of"], request)
        if sub is TruthValue.TRUE:
            return TruthValue.FALSE
        if sub is TruthValue.FALSE:
            return TruthValue.TRUE
        return TruthValue.INDETERMINATE

    return _eval_leaf(condition, request)
