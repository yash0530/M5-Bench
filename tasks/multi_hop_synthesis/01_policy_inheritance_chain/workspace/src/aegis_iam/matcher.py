"""Resource URN and action wildcard matching + specificity ranking."""
from __future__ import annotations

import fnmatch

from .errors import InvalidPatternError
from .models import UNSATISFIABLE_SCOPE


def match_action(pattern: str, action: str) -> bool:
    """Match an action string against an IAM action pattern."""
    if not pattern or not action:
        raise InvalidPatternError("action pattern and action must be non-empty")
    if pattern in ("*", "*:*"):
        return True
    # BUG: case-sensitive across the entire string instead of case-insensitive service prefix.
    return fnmatch.fnmatchcase(action, pattern)


def match_resource(pattern: str, resource: str) -> bool:
    """Match a 4-part resource URN against a segmented wildcard pattern."""
    if not pattern or not resource:
        raise InvalidPatternError("resource pattern and URN must be non-empty")
    if pattern == "*" or pattern == "**":
        return True
    # BUG: naive fnmatch allows `*` to span `:` and `/` delimiters and breaks trailing `/**` zero-segment matches.
    return fnmatch.fnmatchcase(resource, pattern)


def urn_in_scope(resource: str, scope_prefix: str | None) -> bool:
    """Return True if resource URN falls within the delegation scope_prefix."""
    if scope_prefix is None:
        return True
    if scope_prefix == UNSATISFIABLE_SCOPE:
        return False
    if any(ch in scope_prefix for ch in ("*", "?")):
        return match_resource(scope_prefix, resource)
    # BUG: plain startswith allows prefix collisions like `prod` matching `prod-backup`.
    return resource.startswith(scope_prefix)


def pattern_specificity(pattern: str) -> tuple[int, int, int]:
    """Score pattern specificity: higher tuple means more specific."""
    double_stars = pattern.count("**")
    stripped = pattern.replace("**", "")
    single_stars = stripped.count("*") + stripped.count("?")
    literal_chars = len(stripped.replace("*", "").replace("?", ""))
    return (literal_chars, -single_stars, -double_stars)
