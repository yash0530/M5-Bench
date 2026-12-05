# arbgraph

Exact shortest-path routing with negative-edge cycles and exact rational FX
arbitrage detection.

## Data Model

* `Edge(src: str, dst: str, weight: Decimal | int | str)`
  * Rejects `float` and `bool` weights with `TypeError`; requires finite
    `Decimal` values (`ValueError` otherwise).
* `RateEdge(src: str, dst: str, rate: Decimal | int | str)`
  * Rejects `float` and `bool` rates with `TypeError`; requires finite
    `Decimal > 0` (`ValueError` otherwise).
* `PathResult(status, distance, path)`
  * `status` is one of `"REACHABLE"`, `"UNREACHABLE"`, `"NEG_CYCLE"`.
  * For `"REACHABLE"`: `distance` is the exact `Decimal` minimum path weight
    (free of 28-digit default `Decimal` context truncation), and `path` is the
    **lexicographically smallest simple path** (`tuple[str, ...]`) from
    `source` achieving `distance`.
  * For `"UNREACHABLE"` and `"NEG_CYCLE"`: `distance is None` and `path is None`.
* `ConversionResult(status, rate, path)`
  * `status` is one of `"REACHABLE"`, `"UNREACHABLE"`, `"ARBITRAGE"`.
  * For `"REACHABLE"`: `rate` is the exact `fractions.Fraction` maximum product
    rate (`1` for `source` to itself), and `path` is the **lexicographically
    smallest simple path** achieving `rate`.
  * For `"UNREACHABLE"` and `"ARBITRAGE"`: `rate is None` and `path is None`.

## Public API

* `shortest_paths(nodes: Iterable[str], edges: Iterable[Edge], source: str) -> dict[str, PathResult]`
  * Raises `KeyError` if `source` or any edge endpoint is not in `nodes`.
  * Only negative cycles **reachable from `source`** affect results: any vertex
    reachable from `source` that can also be reached from a `source`-reachable
    negative cycle has `status = "NEG_CYCLE"`. Negative cycles unreachable from
    `source` are ignored.
  * Zero-weight cycles (`sum == 0`) are **not** negative cycles; optimal paths
    must be simple (no repeated vertices) and break ties by lexicographically
    smallest vertex tuple.

* `best_conversion_rates(nodes: Iterable[str], edges: Iterable[RateEdge], source: str) -> dict[str, ConversionResult]`
  * Exact multiplicative analogue of `shortest_paths` over positive rational
    rates: an arbitrage cycle is a directed cycle whose exact product is
    strictly `> 1` (unit-product cycles `== 1` are not arbitrage).
  * Every vertex reachable from a `source`-reachable arbitrage cycle gets
    `status = "ARBITRAGE"`.

* `find_arbitrage_cycle(nodes: Iterable[str], edges: Iterable[RateEdge]) -> tuple[str, ...] | None`
  * Searches the entire graph for any directed simple cycle `(v0, v1, ..., vk, v0)`
    whose exact product of edge rates is strictly `> 1`. Returns `None` if no
    arbitrage cycle exists.
