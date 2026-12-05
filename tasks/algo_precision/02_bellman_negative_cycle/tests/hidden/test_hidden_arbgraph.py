"""Hidden tests for exact arithmetic, cycle reachability, and lexicographic paths."""

import random
from decimal import Decimal
from fractions import Fraction

import pytest

from arbgraph import (
    Edge,
    RateEdge,
    best_conversion_rates,
    find_arbitrage_cycle,
    shortest_paths,
)


def test_validation_rejects_floats_and_invalid_endpoints():
    with pytest.raises(TypeError):
        Edge("A", "B", 0.5)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        RateEdge("A", "B", 1.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        RateEdge("A", "B", 0)
    with pytest.raises(KeyError):
        shortest_paths(["A", "B"], [Edge("A", "B", 1)], "Z")
    with pytest.raises(KeyError):
        shortest_paths(["A", "B"], [Edge("A", "Z", 1)], "A")


def test_negative_cycle_propagation_vs_unreachable_cycle():
    nodes = ["S", "N1", "N2", "D1", "D2", "D3", "OK", "U1", "U2"]
    edges = [
        Edge("S", "OK", Decimal("3.5")),
        Edge("S", "N1", Decimal("2")),
        Edge("N1", "N2", Decimal("1")),
        Edge("N2", "N1", Decimal("-2")),  # reachable neg cycle (sum = -1)
        Edge("N2", "D1", Decimal("100")),
        Edge("D1", "D2", Decimal("100")),
        Edge("D2", "D3", Decimal("100")),
        Edge("D3", "OK", Decimal("100")),  # Wait: OK IS reachable from neg cycle too!
    ]
    # Add an isolated node OK2 not reachable from N1/N2
    nodes.append("OK2")
    edges.extend([
        Edge("S", "OK2", Decimal("7.25")),
        Edge("U1", "U2", Decimal("-10")),
        Edge("U2", "U1", Decimal("-10")),  # unreachable neg cycle
    ])
    res = shortest_paths(nodes, edges, "S")
    assert res["S"].status == "REACHABLE" and res["S"].distance == Decimal("0")
    assert res["OK2"].status == "REACHABLE" and res["OK2"].distance == Decimal("7.25")
    for k in ("N1", "N2", "D1", "D2", "D3", "OK"):
        assert res[k].status == "NEG_CYCLE" and res[k].distance is None and res[k].path is None
    for k in ("U1", "U2"):
        assert res[k].status == "UNREACHABLE" and res[k].distance is None


def test_source_itself_in_negative_cycle():
    nodes = ["S", "A", "B"]
    edges = [Edge("S", "A", 1), Edge("A", "S", -2), Edge("A", "B", 5)]
    res = shortest_paths(nodes, edges, "S")
    assert res["S"].status == "NEG_CYCLE"
    assert res["A"].status == "NEG_CYCLE"
    assert res["B"].status == "NEG_CYCLE"


def test_precision_cancellation_and_tiny_cycles():
    # Exact 0.1 + 0.2 - 0.3 == 0 (NOT negative)
    nodes = ["A", "B", "C"]
    zero_edges = [
        Edge("A", "B", Decimal("0.1")),
        Edge("B", "C", Decimal("0.2")),
        Edge("C", "A", Decimal("-0.3")),
    ]
    sp0 = shortest_paths(nodes, zero_edges, "A")
    assert sp0["A"].status == "REACHABLE" and sp0["A"].distance == Decimal("0")
    assert sp0["B"].distance == Decimal("0.1")
    assert sp0["C"].distance == Decimal("0.3")

    # 1E+30 + 1E-25 - 1E+30 - 2E-25 == -1E-25 -> MUST detect negative cycle!
    tiny_neg = [
        Edge("A", "B", Decimal("1E30")),
        Edge("B", "C", Decimal("1E-25")),
        Edge("C", "A", Decimal("-1000000000000000000000000000000.0000000000000000000000002")),
    ]
    sp_tiny = shortest_paths(nodes, tiny_neg, "A")
    assert sp_tiny["A"].status == "NEG_CYCLE"
    assert sp_tiny["B"].status == "NEG_CYCLE"
    assert sp_tiny["C"].status == "NEG_CYCLE"

    # Tiny positive path precision preserved (> 28 digits)
    tiny_pos = [
        Edge("A", "B", Decimal("1E30")),
        Edge("B", "C", Decimal("1E-25")),
        Edge("C", "A", Decimal("-1E30")),
    ]
    sp_pos = shortest_paths(nodes, tiny_pos, "A")
    assert sp_pos["C"].status == "REACHABLE"
    assert sp_pos["C"].distance == Decimal("1000000000000000000000000000000.0000000000000000000000001")


def test_arbitrage_precision_and_downstream_propagation():
    nodes = ["USD", "EUR", "GBP", "JPY", "CHF"]
    # Exact unit-product loop USD->EUR->GBP->USD = 0.1 * 0.2 * 50 = 1
    edges = [
        RateEdge("USD", "EUR", Decimal("0.1")),
        RateEdge("EUR", "GBP", Decimal("0.2")),
        RateEdge("GBP", "USD", Decimal("50")),
        RateEdge("GBP", "JPY", Decimal("180")),
    ]
    assert find_arbitrage_cycle(nodes, edges) is None
    res = best_conversion_rates(nodes, edges, "USD")
    assert res["USD"].status == "REACHABLE" and res["USD"].rate == Fraction(1)
    assert res["JPY"].status == "REACHABLE" and res["JPY"].rate == Fraction(36, 10)
    assert res["CHF"].status == "UNREACHABLE"

    # Tiny real arbitrage: 1.00000000000000000001 > 1 (invisible to float64!)
    tiny_arb = [
        RateEdge("USD", "EUR", Decimal("1.00000000000000000001")),
        RateEdge("EUR", "USD", Decimal("1")),
        RateEdge("EUR", "JPY", Decimal("150")),
    ]
    cyc = find_arbitrage_cycle(nodes, tiny_arb)
    assert cyc is not None and cyc[0] == cyc[-1]
    res_arb = best_conversion_rates(nodes, tiny_arb, "USD")
    assert res_arb["USD"].status == "ARBITRAGE"
    assert res_arb["EUR"].status == "ARBITRAGE"
    assert res_arb["JPY"].status == "ARBITRAGE"
    assert res_arb["CHF"].status == "UNREACHABLE"


def test_lexicographic_paths_with_zero_cycles_and_parallel_edges():
    nodes = ["S", "A", "B", "C", "D"]
    edges = [
        Edge("S", "C", 0),
        Edge("S", "B", 0),
        Edge("B", "A", 0),
        Edge("A", "B", 0),  # 0-weight cycle A <-> B
        Edge("B", "D", 0),
        Edge("C", "D", 0),
        Edge("A", "D", 1),
        Edge("A", "D", 0),  # parallel lighter edge
    ]
    res = shortest_paths(nodes, edges, "S")
    assert res["D"].distance == Decimal("0")
    # ("S", "B", "A", "D") < ("S", "B", "D") < ("S", "C", "D")
    assert res["D"].path == ("S", "B", "A", "D")


def test_randomized_differential_against_bruteforce_simple_paths():
    rng = random.Random(202602)
    for _ in range(120):
        n = rng.randint(4, 7)
        nodes = [f"N{i}" for i in range(n)]
        source = "N0"
        edges: list[Edge] = []
        for _ in range(rng.randint(n, n * 3)):
            u = rng.choice(nodes)
            v = rng.choice(nodes)
            w = Decimal(rng.randint(-3, 5)) / Decimal(10)
            edges.append(Edge(u, v, w))

        res = shortest_paths(nodes, edges, source)

        # Brute-force all simple paths & cycles reachable from source
        adj: dict[str, dict[str, Fraction]] = {u: {} for u in nodes}
        for e in edges:
            fw = Fraction(e.weight)
            if e.dst not in adj[e.src] or fw < adj[e.src][e.dst]:
                adj[e.src][e.dst] = fw

        # Reachable set
        reach = {source}
        stack = [source]
        while stack:
            u = stack.pop()
            for v in adj[u]:
                if v not in reach:
                    reach.add(v)
                    stack.append(v)

        # Find all nodes on any negative simple cycle reachable from source
        neg_cycle_members: set[str] = set()
        for start in reach:
            # DFS for simple cycles starting at start
            def dfs_cyc(u: str, total: Fraction, visited: set[str]) -> None:
                for v, w in adj[u].items():
                    if v == start and total + w < 0:
                        neg_cycle_members.add(start)
                        return
                    if v not in visited:
                        visited.add(v)
                        dfs_cyc(v, total + w, visited)
                        visited.remove(v)

            dfs_cyc(start, Fraction(0), {start})

        # Propagate downstream from neg_cycle_members
        neg_reach = set(neg_cycle_members)
        stack = list(neg_reach)
        while stack:
            u = stack.pop()
            for v in adj[u]:
                if v not in neg_reach:
                    neg_reach.add(v)
                    stack.append(v)

        # Enumerate all simple paths for clean nodes
        best: dict[str, tuple[Fraction, tuple[str, ...]]] = {source: (Fraction(0), (source,))}

        def dfs_paths(u: str, total: Fraction, path: list[str]) -> None:
            for v, w in adj[u].items():
                if v in path:
                    continue
                np = (*path, v)
                nt = total + w
                if v not in best or (nt, np) < best[v]:
                    best[v] = (nt, np)
                dfs_paths(v, nt, list(np))

        dfs_paths(source, Fraction(0), [source])

        for u in nodes:
            if u not in reach:
                assert res[u].status == "UNREACHABLE"
            elif u in neg_reach:
                assert res[u].status == "NEG_CYCLE"
            else:
                assert res[u].status == "REACHABLE"
                exp_d, exp_p = best[u]
                assert Fraction(res[u].distance) == exp_d  # type: ignore[arg-type]
                assert res[u].path == exp_p
