"""Resource URN and action wildcard matching + specificity ranking."""
from __future__ import annotations

import re

from .errors import InvalidPatternError
from .models import UNSATISFIABLE_SCOPE


def _segment_glob_match(pattern: str, value: str) -> bool:
    parts: list[str] = ["^"]
    for ch in pattern:
        if ch == "*":
            parts.append("[^:/]*")
        elif ch == "?":
            parts.append("[^:/]")
        else:
            parts.append(re.escape(ch))
    parts.append("$")
    return re.match("".join(parts), value) is not None


def match_action(pattern: str, action: str) -> bool:
    """Match an action string against an IAM action pattern."""
    if not pattern or not action:
        raise InvalidPatternError("action pattern and action must be non-empty")
    if pattern in ("*", "*:*"):
        return True
    if ":" not in pattern or ":" not in action:
        raise InvalidPatternError(f"invalid action format: {pattern!r} vs {action!r}")
    pat_svc, pat_verb = pattern.split(":", 1)
    act_svc, act_verb = action.split(":", 1)
    return _segment_glob_match(pat_svc.lower(), act_svc.lower()) and _segment_glob_match(pat_verb, act_verb)


def match_resource(pattern: str, resource: str) -> bool:
    """Match a 4-part resource URN against a segmented wildcard pattern."""
    if not pattern or not resource:
        raise InvalidPatternError("resource pattern and URN must be non-empty")
    if pattern in ("*", "**"):
        return True

    pat_parts = pattern.split(":", 3)
    res_parts = resource.split(":", 3)

    if pat_parts[-1] == "**":
        prefix_len = len(pat_parts) - 1
        if len(res_parts) < prefix_len:
            return False
        return all(_segment_glob_match(pat_parts[i], res_parts[i]) for i in range(prefix_len))

    if len(pat_parts) != 4:
        raise InvalidPatternError(f"resource pattern must have 4 colon segments or trailing ':**': {pattern!r}")
    if len(res_parts) != 4:
        return False

    for i in range(3):
        if not _segment_glob_match(pat_parts[i], res_parts[i]):
            return False

    pat_segs = pat_parts[3].split("/")
    res_segs = res_parts[3].split("/")

    if pat_segs[-1] == "**":
        prefix_segs = pat_segs[:-1]
        if len(res_segs) < len(prefix_segs):
            return False
        return all(_segment_glob_match(p, r) for p, r in zip(prefix_segs, res_segs))

    if len(pat_segs) != len(res_segs):
        return False
    return all(_segment_glob_match(p, r) for p, r in zip(pat_segs, res_segs))


def urn_in_scope(resource: str, scope_prefix: str | None) -> bool:
    """Return True if resource URN falls within the delegation scope_prefix."""
    if scope_prefix is None:
        return True
    if scope_prefix == UNSATISFIABLE_SCOPE:
        return False
    if any(ch in scope_prefix for ch in ("*", "?")):
        return match_resource(scope_prefix, resource)
    if scope_prefix.endswith((":", "/")):
        return resource.startswith(scope_prefix)
    return (
        resource == scope_prefix
        or resource.startswith(scope_prefix + ":")
        or resource.startswith(scope_prefix + "/")
    )


def pattern_specificity(pattern: str) -> tuple[int, int, int]:
    """Score pattern specificity: higher tuple means more specific."""
    double_stars = pattern.count("**")
    stripped = pattern.replace("**", "")
    single_stars = stripped.count("*") + stripped.count("?")
    literal_chars = len(stripped.replace("*", "").replace("?", ""))
    return (literal_chars, -single_stars, -double_stars)
