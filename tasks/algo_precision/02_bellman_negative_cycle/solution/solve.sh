#!/usr/bin/env bash
set -euo pipefail

cat > src/arbgraph/solver.py <<'PYEOF'
"""Exact rational/Decimal shortest-path and arbitrage solver."""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction
from typing import Iterable, Literal


def _parse_decimal(val: Decimal | int | str, *, positive: bool = False) -> Decimal:
    if isinstance(val, (bool, float)):
        raise TypeError("float and bool values are not allowed; use Decimal, int, or str")
    d = val if isinstance(val, Decimal) else Decimal(str(val))
    if not d.is_finite():
        raise ValueError(f"non-finite value: {val}")
    if positive and d <= 0:
        raise ValueError(f"rate must be > 0, got {val}")
    return d


def _fraction_to_decimal(f: Fraction) -> Decimal:
    """Convert an exact terminating decimal Fraction back to Decimal without rounding."""
    num, den = f.numerator, f.denominator
    if num == 0:
        return Decimal(0)
    if den == 1:
        return Decimal(num)
    a = 0
    while den % 2 == 0:
        den //= 2
        a += 1
    b = 0
    while den % 5 == 0:
        den //= 5
        b += 1
    if den != 1:
        raise ValueError(f"non-terminating decimal fraction: {f}")
    k = max(a, b)
    scaled = num * (2 ** (k - a)) * (5 ** (k - b))
    with localcontext() as ctx:
        ctx.prec = max(len(str(abs(scaled))) + 16, 64)
        return Decimal(scaled).scaleb(-k).normalize()


@dataclass(frozen=True)
class Edge:
    src: str
    dst: str
    weight: Decimal

    def __init__(self, src: str, dst: str, weight: Decimal | int | str) -> None:
        object.__setattr__(self, "src", src)
        object.__setattr__(self, "dst", dst)
        object.__setattr__(self, "weight", _parse_decimal(weight))


@dataclass(frozen=True)
class RateEdge:
    src: str
    dst: str
    rate: Decimal

    def __init__(self, src: str, dst: str, rate: Decimal | int | str) -> None:
        object.__setattr__(self, "src", src)
        object.__setattr__(self, "dst", dst)
        object.__setattr__(self, "rate", _parse_decimal(rate, positive=True))


@dataclass(frozen=True)
class PathResult:
    status: Literal["REACHABLE", "UNREACHABLE", "NEG_CYCLE"]
    distance: Decimal | None
    path: tuple[str, ...] | None


@dataclass(frozen=True)
class ConversionResult:
    status: Literal["REACHABLE", "UNREACHABLE", "ARBITRAGE"]
    rate: Fraction | None
    path: tuple[str, ...] | None


def _bfs_reachable(start: str | Iterable[str], adj: dict[str, list[str]]) -> set[str]:
    seeds = [start] if isinstance(start, str) else list(start)
    visited = set(seeds)
    q = deque(seeds)
    while q:
        u = q.popleft()
        for v in adj.get(u, ()):
            if v not in visited:
                visited.add(v)
                q.append(v)
    return visited


def shortest_paths(
    nodes: Iterable[str], edges: Iterable[Edge], source: str
) -> dict[str, PathResult]:
    """Compute exact shortest paths with reachable negative-cycle propagation and lex tie-break."""
    node_list = sorted(set(nodes))
    node_set = set(node_list)
    if source not in node_set:
        raise KeyError(f"unknown source: {source}")

    best_edge: dict[tuple[str, str], Fraction] = {}
    adj: dict[str, list[str]] = defaultdict(list)
    for e in edges:
        if e.src not in node_set or e.dst not in node_set:
            raise KeyError(f"unknown edge endpoint: {e}")
        w = Fraction(e.weight)
        key = (e.src, e.dst)
        if key not in best_edge:
            best_edge[key] = w
            adj[e.src].append(e.dst)
        elif w < best_edge[key]:
            best_edge[key] = w

    reachable = _bfs_reachable(source, adj)
    reach_edges = sorted(
        (u, v, w) for (u, v), w in best_edge.items() if u in reachable and v in reachable
    )

    dist: dict[str, Fraction] = {source: Fraction(0)}
    n_reach = len(reachable)
    for _ in range(max(0, n_reach - 1)):
        changed = False
        for u, v, w in reach_edges:
            if u in dist:
                cand = dist[u] + w
                if v not in dist or cand < dist[v]:
                    dist[v] = cand
                    changed = True
        if not changed:
            break

    neg_seeds: list[str] = []
    for u, v, w in reach_edges:
        if u in dist and (v not in dist or dist[u] + w < dist[v]):
            neg_seeds.append(v)

    neg_nodes = _bfs_reachable(neg_seeds, adj) if neg_seeds else set()
    clean = reachable - neg_nodes

    best_dist: dict[str, Fraction] = {}
    best_path: dict[str, tuple[str, ...]] = {}
    if source in clean:
        best_dist[source] = Fraction(0)
        best_path[source] = (source,)
        clean_edges = [(u, v, w) for u, v, w in reach_edges if u in clean and v in clean]
        for _ in range(max(0, len(clean) - 1)):
            changed = False
            for u, v, w in clean_edges:
                if u not in best_dist or v in best_path[u]:
                    continue
                cand_d = best_dist[u] + w
                cand_p = best_path[u] + (v,)
                if (
                    v not in best_dist
                    or cand_d < best_dist[v]
                    or (cand_d == best_dist[v] and cand_p < best_path[v])
                ):
                    best_dist[v] = cand_d
                    best_path[v] = cand_p
                    changed = True
            if not changed:
                break

    out: dict[str, PathResult] = {}
    for u in node_list:
        if u not in reachable:
            out[u] = PathResult("UNREACHABLE", None, None)
        elif u in neg_nodes:
            out[u] = PathResult("NEG_CYCLE", None, None)
        else:
            out[u] = PathResult("REACHABLE", _fraction_to_decimal(best_dist[u]), best_path[u])
    return out


def best_conversion_rates(
    nodes: Iterable[str], edges: Iterable[RateEdge], source: str
) -> dict[str, ConversionResult]:
    """Compute exact maximum conversion rates with arbitrage propagation and lex tie-break."""
    node_list = sorted(set(nodes))
    node_set = set(node_list)
    if source not in node_set:
        raise KeyError(f"unknown source: {source}")

    best_edge: dict[tuple[str, str], Fraction] = {}
    adj: dict[str, list[str]] = defaultdict(list)
    for e in edges:
        if e.src not in node_set or e.dst not in node_set:
            raise KeyError(f"unknown edge endpoint: {e}")
        r = Fraction(e.rate)
        key = (e.src, e.dst)
        if key not in best_edge:
            best_edge[key] = r
            adj[e.src].append(e.dst)
        elif r > best_edge[key]:
            best_edge[key] = r

    reachable = _bfs_reachable(source, adj)
    reach_edges = sorted(
        (u, v, r) for (u, v), r in best_edge.items() if u in reachable and v in reachable
    )

    rate: dict[str, Fraction] = {source: Fraction(1)}
    n_reach = len(reachable)
    for _ in range(max(0, n_reach - 1)):
        changed = False
        for u, v, r in reach_edges:
            if u in rate:
                cand = rate[u] * r
                if v not in rate or cand > rate[v]:
                    rate[v] = cand
                    changed = True
        if not changed:
            break

    arb_seeds: list[str] = []
    for u, v, r in reach_edges:
        if u in rate and (v not in rate or rate[u] * r > rate[v]):
            arb_seeds.append(v)

    arb_nodes = _bfs_reachable(arb_seeds, adj) if arb_seeds else set()
    clean = reachable - arb_nodes

    best_rate: dict[str, Fraction] = {}
    best_path: dict[str, tuple[str, ...]] = {}
    if source in clean:
        best_rate[source] = Fraction(1)
        best_path[source] = (source,)
        clean_edges = [(u, v, r) for u, v, r in reach_edges if u in clean and v in clean]
        for _ in range(max(0, len(clean) - 1)):
            changed = False
            for u, v, r in clean_edges:
                if u not in best_rate or v in best_path[u]:
                    continue
                cand_r = best_rate[u] * r
                cand_p = best_path[u] + (v,)
                if (
                    v not in best_rate
                    or cand_r > best_rate[v]
                    or (cand_r == best_rate[v] and cand_p < best_path[v])
                ):
                    best_rate[v] = cand_r
                    best_path[v] = cand_p
                    changed = True
            if not changed:
                break

    out: dict[str, ConversionResult] = {}
    for u in node_list:
        if u not in reachable:
            out[u] = ConversionResult("UNREACHABLE", None, None)
        elif u in arb_nodes:
            out[u] = ConversionResult("ARBITRAGE", None, None)
        else:
            out[u] = ConversionResult("REACHABLE", best_rate[u], best_path[u])
    return out


def find_arbitrage_cycle(
    nodes: Iterable[str], edges: Iterable[RateEdge]
) -> tuple[str, ...] | None:
    """Return a simple directed cycle with exact rate product > 1, or None."""
    node_list = sorted(set(nodes))
    node_set = set(node_list)
    best_edge: dict[tuple[str, str], Fraction] = {}
    for e in edges:
        if e.src not in node_set or e.dst not in node_set:
            raise KeyError(f"unknown edge endpoint: {e}")
        r = Fraction(e.rate)
        key = (e.src, e.dst)
        if key not in best_edge or r > best_edge[key]:
            best_edge[key] = r

    if not node_list:
        return None

    for (u, v), r in sorted(best_edge.items()):
        if u == v and r > 1:
            return (u, u)

    edge_list = sorted((u, v, r) for (u, v), r in best_edge.items())
    best: dict[str, Fraction] = {u: Fraction(1) for u in node_list}
    pred: dict[str, str | None] = {u: None for u in node_list}
    n = len(node_list)

    for _ in range(max(0, n - 1)):
        changed = False
        for u, v, r in edge_list:
            cand = best[u] * r
            if cand > best[v]:
                best[v] = cand
                pred[v] = u
                changed = True
        if not changed:
            break

    for u, v, r in edge_list:
        if best[u] * r > best[v]:
            pred[v] = u
            cur: str | None = v
            for _ in range(n):
                assert cur is not None
                cur = pred[cur]
            assert cur is not None
            seen_pos: dict[str, int] = {}
            walk: list[str] = []
            while cur not in seen_pos:
                seen_pos[cur] = len(walk)
                walk.append(cur)
                nxt = pred[cur]
                assert nxt is not None
                cur = nxt
            cycle = walk[seen_pos[cur] :]
            cycle.append(cur)
            cycle.reverse()
            return tuple(cycle)

    return None
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for exact precision, negative-cycle propagation, and lex tie-breaking."""

from decimal import Decimal

from arbgraph import (
    Edge,
    RateEdge,
    best_conversion_rates,
    find_arbitrage_cycle,
    shortest_paths,
)


def test_downstream_negative_cycle_propagation_and_isolation():
    nodes = ["S", "A", "B", "C", "D", "X", "Y"]
    edges = [
        Edge("S", "A", 1),
        Edge("A", "B", -2),
        Edge("B", "A", -1),  # reachable neg cycle A <-> B
        Edge("B", "C", 5),
        Edge("C", "D", 10),  # downstream from neg cycle
        Edge("X", "Y", -5),
        Edge("Y", "X", -5),  # unreachable neg cycle
    ]
    res = shortest_paths(nodes, edges, "S")
    assert res["A"].status == "NEG_CYCLE"
    assert res["B"].status == "NEG_CYCLE"
    assert res["C"].status == "NEG_CYCLE"
    assert res["D"].status == "NEG_CYCLE"
    assert res["X"].status == "UNREACHABLE"
    assert res["Y"].status == "UNREACHABLE"


def test_exact_decimal_and_rational_no_float_drift():
    # Exact unit-product cycle 0.1 * 0.2 * 50 == 1 must NOT trigger arbitrage
    nodes = ["A", "B", "C"]
    unit_rates = [
        RateEdge("A", "B", Decimal("0.1")),
        RateEdge("B", "C", Decimal("0.2")),
        RateEdge("C", "A", Decimal("50")),
    ]
    assert find_arbitrage_cycle(nodes, unit_rates) is None
    conv = best_conversion_rates(nodes, unit_rates, "A")
    assert conv["C"].status == "REACHABLE"

    # High-precision cancellation: 1e30 + 1e-25 - 1e30 == 1e-25
    edges = [
        Edge("A", "B", Decimal("1E30")),
        Edge("B", "C", Decimal("1E-25")),
        Edge("C", "A", Decimal("-1E30")),
    ]
    sp = shortest_paths(nodes, edges, "A")
    assert sp["A"].status == "REACHABLE"
    assert sp["B"].status == "REACHABLE"
    assert sp["C"].status == "REACHABLE"
    assert sp["C"].distance == Decimal("1000000000000000000000000000000.0000000000000000000000001")


def test_lexicographic_shortest_path_tie_breaking():
    nodes = ["S", "B", "A", "T"]
    edges = [
        Edge("S", "B", 2),
        Edge("B", "T", 3),
        Edge("S", "A", 2),
        Edge("A", "T", 3),
    ]
    sp = shortest_paths(nodes, edges, "S")
    assert sp["T"].distance == Decimal("5")
    assert sp["T"].path == ("S", "A", "T")
PYEOF
