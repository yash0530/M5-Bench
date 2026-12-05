"""Role DAG traversal and scoped delegation resolution."""
from __future__ import annotations

from collections import deque

from .errors import HierarchyCycleError, UnknownRoleError
from .models import UNSATISFIABLE_SCOPE, EffectiveRole, RequestContext, RoleDefinition


def narrow_scope(outer: str | None, inner: str | None) -> str | None:
    """Combine an outer scope constraint with an inner scope constraint."""
    if outer is None:
        return inner
    if inner is None:
        return outer
    if outer == UNSATISFIABLE_SCOPE or inner == UNSATISFIABLE_SCOPE:
        return UNSATISFIABLE_SCOPE
    # BUG: overwrites outer scope with inner scope instead of intersecting prefixes.
    return inner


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
        # BUG: strict `<` misses boundary equality (`timestamp_utc == active_until`),
        # and drops grantor authorization / scope narrowing across hops.
        if grant.active_until is not None and not (request.timestamp_utc < grant.active_until):
            continue
        rdef = roles[grant.grantee_role]
        scope = narrow_scope(grant.scope_prefix, rdef.default_scope_prefix)
        queue.append((grant.grantee_role, 0, scope, (f"delegation:{grant.grant_id}", grant.grantee_role), grant.max_depth))

    # BUG: deduplicating solely by role_id drops distinct scoped or unrestricted paths.
    seen_roles: set[str] = set()
    results: list[EffectiveRole] = []

    while queue:
        role_id, depth, scope, path, deleg_remaining = queue.popleft()
        if role_id in seen_roles:
            continue
        seen_roles.add(role_id)

        results.append(
            EffectiveRole(
                role_id=role_id,
                depth=depth,
                scope_prefix=scope,
                via_path=path,
            )
        )

        if deleg_remaining is not None:
            # BUG: off-by-one stops when deleg_remaining <= 1 instead of <= 0.
            if deleg_remaining <= 1:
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

    results.sort(key=lambda er: (er.depth, er.role_id, er.scope_prefix or ""))
    return tuple(results)
