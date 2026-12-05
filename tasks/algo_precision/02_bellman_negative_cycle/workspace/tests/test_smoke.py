"""Public smoke tests for arbgraph (basic integer shortest paths and simple arbitrage)."""

from decimal import Decimal
from fractions import Fraction

from arbgraph import (
    Edge,
    RateEdge,
    best_conversion_rates,
    find_arbitrage_cycle,
    shortest_paths,
)


def test_basic_shortest_paths():
    nodes = ["S", "A", "B", "U"]
    edges = [
        Edge("S", "A", 4),
        Edge("S", "B", 10),
        Edge("A", "B", -2),
    ]
    res = shortest_paths(nodes, edges, "S")
    assert res["S"].status == "REACHABLE" and res["S"].distance == Decimal("0")
    assert res["A"].distance == Decimal("4") and res["A"].path == ("S", "A")
    assert res["B"].distance == Decimal("2") and res["B"].path == ("S", "A", "B")
    assert res["U"].status == "UNREACHABLE" and res["U"].distance is None


def test_basic_arbitrage_and_conversion():
    nodes = ["USD", "EUR", "GBP"]
    edges = [
        RateEdge("USD", "EUR", Decimal("0.9")),
        RateEdge("EUR", "GBP", Decimal("0.8")),
        RateEdge("USD", "GBP", Decimal("0.7")),
    ]
    assert find_arbitrage_cycle(nodes, edges) is None
    conv = best_conversion_rates(nodes, edges, "USD")
    assert conv["GBP"].status == "REACHABLE"
    assert conv["GBP"].rate == Fraction(72, 100)
    assert conv["GBP"].path == ("USD", "EUR", "GBP")
