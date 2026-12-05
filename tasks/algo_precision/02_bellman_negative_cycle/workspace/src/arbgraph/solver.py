"""Shortest-path and arbitrage solver (naive float-based initial implementation)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal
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


def shortest_paths(
    nodes: Iterable[str], edges: Iterable[Edge], source: str
) -> dict[str, PathResult]:
    """Compute shortest paths (buggy: uses float, misses downstream propagation, no lex tie-break)."""
    node_list = sorted(set(nodes))
    node_set = set(node_list)
    if source not in node_set:
        raise KeyError(f"unknown source: {source}")
    edge_list = list(edges)
    for e in edge_list:
        if e.src not in node_set or e.dst not in node_set:
            raise KeyError(f"unknown edge endpoint: {e}")

    # Bug 1: uses float weights (catastrophic cancellation / rounding error)
    dist: dict[str, float] = {u: math.inf for u in node_list}
    pred: dict[str, str | None] = {u: None for u in node_list}
    dist[source] = 0.0

    n = len(node_list)
    for _ in range(max(0, n - 1)):
        for e in edge_list:
            if dist[e.src] != math.inf:
                cand = dist[e.src] + float(e.weight)
                if cand < dist[e.dst]:
                    dist[e.dst] = cand
                    pred[e.dst] = e.src

    # Bug 2: only marks nodes relaxed on pass n, without propagating downstream
    neg_nodes: set[str] = set()
    for e in edge_list:
        if dist[e.src] != math.inf:
            if dist[e.src] + float(e.weight) < dist[e.dst]:
                neg_nodes.add(e.dst)

    out: dict[str, PathResult] = {}
    for u in node_list:
        if u in neg_nodes:
            out[u] = PathResult("NEG_CYCLE", None, None)
        elif dist[u] == math.inf:
            out[u] = PathResult("UNREACHABLE", None, None)
        else:
            path: list[str] = []
            cur: str | None = u
            seen: set[str] = set()
            while cur is not None and cur not in seen:
                seen.add(cur)
                path.append(cur)
                cur = pred[cur]
            path.reverse()
            out[u] = PathResult("REACHABLE", Decimal(str(dist[u])), tuple(path))
    return out


def best_conversion_rates(
    nodes: Iterable[str], edges: Iterable[RateEdge], source: str
) -> dict[str, ConversionResult]:
    """Compute best conversion rates (buggy: uses -log(float) and misses propagation)."""
    node_list = sorted(set(nodes))
    node_set = set(node_list)
    if source not in node_set:
        raise KeyError(f"unknown source: {source}")
    edge_list = list(edges)
    for e in edge_list:
        if e.src not in node_set or e.dst not in node_set:
            raise KeyError(f"unknown edge endpoint: {e}")

    # Bug: -math.log(float(rate)) produces false arbitrage on 0.1 * 0.2 * 50
    dist: dict[str, float] = {u: math.inf for u in node_list}
    prod: dict[str, Fraction] = {}
    pred: dict[str, str | None] = {u: None for u in node_list}
    dist[source] = 0.0
    prod[source] = Fraction(1)

    n = len(node_list)
    for _ in range(max(0, n - 1)):
        for e in edge_list:
            if dist[e.src] != math.inf:
                cand = dist[e.src] - math.log(float(e.rate))
                if cand < dist[e.dst]:
                    dist[e.dst] = cand
                    prod[e.dst] = prod[e.src] * Fraction(e.rate)
                    pred[e.dst] = e.src

    arb_nodes: set[str] = set()
    for e in edge_list:
        if dist[e.src] != math.inf:
            if dist[e.src] - math.log(float(e.rate)) < dist[e.dst]:
                arb_nodes.add(e.dst)

    out: dict[str, ConversionResult] = {}
    for u in node_list:
        if u in arb_nodes:
            out[u] = ConversionResult("ARBITRAGE", None, None)
        elif dist[u] == math.inf:
            out[u] = ConversionResult("UNREACHABLE", None, None)
        else:
            path: list[str] = []
            cur: str | None = u
            seen: set[str] = set()
            while cur is not None and cur not in seen:
                seen.add(cur)
                path.append(cur)
                cur = pred[cur]
            path.reverse()
            out[u] = ConversionResult("REACHABLE", prod[u], tuple(path))
    return out


def find_arbitrage_cycle(
    nodes: Iterable[str], edges: Iterable[RateEdge]
) -> tuple[str, ...] | None:
    """Detect arbitrage cycle (buggy: uses -math.log(float) and misses precision)."""
    node_list = sorted(set(nodes))
    node_set = set(node_list)
    edge_list = list(edges)
    for e in edge_list:
        if e.src not in node_set or e.dst not in node_set:
            raise KeyError(f"unknown edge endpoint: {e}")

    if not node_list:
        return None

    dist: dict[str, float] = {u: 0.0 for u in node_list}
    pred: dict[str, str | None] = {u: None for u in node_list}
    n = len(node_list)
    for _ in range(max(0, n - 1)):
        for e in edge_list:
            cand = dist[e.src] - math.log(float(e.rate))
            if cand < dist[e.dst]:
                dist[e.dst] = cand
                pred[e.dst] = e.src

    for e in edge_list:
        if dist[e.src] - math.log(float(e.rate)) < dist[e.dst]:
            pred[e.dst] = e.src
            cur: str | None = e.dst
            for _ in range(n):
                if cur is None:
                    return None
                cur = pred[cur]
            if cur is None:
                return None
            cyc = [cur]
            nxt = pred[cur]
            while nxt is not None and nxt != cur:
                cyc.append(nxt)
                nxt = pred[nxt]
            cyc.append(cur)
            cyc.reverse()
            return tuple(cyc)
    return None
