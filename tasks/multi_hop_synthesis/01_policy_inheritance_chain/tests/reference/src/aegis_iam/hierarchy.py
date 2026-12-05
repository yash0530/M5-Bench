"""Role DAG traversal and scoped delegation resolution."""
from __future__ import annotations

from collections import deque

from .errors import HierarchyCycleError, UnknownRoleError
from .matcher import pattern_specificity
from .models import UNSATISFIABLE_SCOPE, EffectiveRole, RequestContext, RoleDefinition


def _strip_glob_tail(prefix: str) -> str:
    if prefix.endswith("/**") or prefix.endswith(":**"):
        return prefix[:-2]
    if prefix.endswith("/*") or prefix.endswith(":*"):
        return prefix[:-1]
    if prefix.endswith("**"):
        return prefix[:-2]
    if prefix.endswith("*"):
        return prefix[:-1]
    return prefix


def _prefix_contains(parent: str, child: str) -> bool:
    if parent == child:
        return True
    if parent.endswith((":", "/")):
        return child.startswith(parent)
    return child.startswith(parent + ":") or child.startswith(parent + "/")


def narrow_scope(outer: str | None, inner: str | None) -> str | None:
    """Combine an outer scope constraint with an inner scope constraint."""
    if outer is None:
        return inner
    if inner is None:
        return outer
    if outer == UNSATISFIABLE_SCOPE or inner == UNSATISFIABLE_SCOPE:
        return UNSATISFIABLE_SCOPE
    if outer == inner:
        return outer

    ob = _strip_glob_tail(outer)
    ib = _strip_glob_tail(inner)
    if ob == ib:
        return outer if pattern_specificity(outer) >= pattern_specificity(inner) else inner
    if _prefix_contains(ob, ib):
        return inner
    if _prefix_contains(ib, ob):
        return outer
    return UNSATISFIABLE_SCOPE


def _check_static_cycles(
    role_id: str,
    roles: dict[str, RoleDefinition],
    visiting: list[str],
    visited: set[str],
) -> None:
    if role_id in visiting:
        idx = visiting.index(role_id)
        cycle = " -> ".join(visiting[idx:] + [role_id])
        raise HierarchyCycleError(f"static role cycle detected: {cycle}")
    if role_id in visited:
        return
    if role_id not in roles:
        raise UnknownRoleError(f"unknown role: {role_id}")
    visiting.append(role_id)
    for parent in roles[role_id].parents:
        _check_static_cycles(parent, roles, visiting, visited)
    visiting.pop()
    visited.add(role_id)


def resolve_effective_roles(
    request: RequestContext,
    roles: dict[str, RoleDefinition],
    *,
    max_role_depth: int = 16,
) -> tuple[EffectiveRole, ...]:
    """Resolve all effective roles for the request principal including delegations."""
    visited_cycles: set[str] = set()
    for direct in request.principal.direct_roles:
        _check_static_cycles(direct, roles, [], visited_cycles)
    for grant in request.delegations:
        if grant.grantee_role in roles:
            _check_static_cycles(grant.grantee_role, roles, [], visited_cycles)
        else:
            raise UnknownRoleError(f"unknown delegated role: {grant.grantee_role}")

    queue: deque[tuple[str, int, str | None, tuple[str, ...], int | None]] = deque()
    for direct in request.principal.direct_roles:
        rdef = roles[direct]
        queue.append((direct, 0, rdef.default_scope_prefix, (direct,), None))

    for grant in request.delegations:
        if grant.active_until is not None and request.timestamp_utc > grant.active_until:
            continue
        rdef = roles[grant.grantee_role]
        scope = narrow_scope(grant.scope_prefix, rdef.default_scope_prefix)
        queue.append(
            (
                grant.grantee_role,
                0,
                scope,
                (f"delegation:{grant.grant_id}", grant.grantee_role),
                grant.max_depth,
            )
        )

    best_by_key: dict[tuple[str, str | None], EffectiveRole] = {}

    while queue:
        role_id, depth, scope, path, deleg_remaining = queue.popleft()
        key = (role_id, scope)
        existing = best_by_key.get(key)
        if existing is not None and existing.depth <= depth:
            continue
        best_by_key[key] = EffectiveRole(
            role_id=role_id,
            depth=depth,
            scope_prefix=scope,
            via_path=path,
        )

        if deleg_remaining is not None:
            if deleg_remaining <= 0:
                continue
            next_remaining: int | None = deleg_remaining - 1
        else:
            if depth >= max_role_depth:
                continue
            next_remaining = None

        for parent_id in roles[role_id].parents:
            parent_def = roles[parent_id]
            next_scope = narrow_scope(scope, parent_def.default_scope_prefix)
            queue.append((parent_id, depth + 1, next_scope, path + (parent_id,), next_remaining))

    results = sorted(
        best_by_key.values(),
        key=lambda er: (er.depth, er.role_id, er.scope_prefix or ""),
    )
    return tuple(results)
