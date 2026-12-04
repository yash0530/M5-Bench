"""Workflow DAG representation, topological sort, and cycle detection."""
from __future__ import annotations

from collections import deque

from .errors import CycleDetectedError, DuplicateTaskError, UnknownTaskError
from .models import Edge, EdgeKind, TaskSpec


class WorkflowDAG:
    """Directed acyclic graph of TaskSpec nodes and typed dependency edges."""

    def __init__(self) -> None:
        self._tasks: dict[str, TaskSpec] = {}
        self._edges: list[Edge] = []
        self._downstream: dict[str, list[Edge]] = {}
        self._upstream: dict[str, list[Edge]] = {}

    def add_task(self, spec: TaskSpec) -> None:
        if spec.task_id in self._tasks:
            raise DuplicateTaskError(f"duplicate task_id {spec.task_id!r}")
        self._tasks[spec.task_id] = spec
        self._downstream[spec.task_id] = []
        self._upstream[spec.task_id] = []

    def task(self, task_id: str) -> TaskSpec:
        if task_id not in self._tasks:
            raise UnknownTaskError(f"unknown task {task_id!r}")
        return self._tasks[task_id]

    def task_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._tasks))

    def edges(self) -> tuple[Edge, ...]:
        return tuple(self._edges)

    def upstream_ids(self, task_id: str) -> tuple[str, ...]:
        self.task(task_id)
        return tuple(e.upstream for e in self._upstream[task_id])

    def downstream_ids(self, task_id: str) -> tuple[str, ...]:
        self.task(task_id)
        return tuple(e.downstream for e in self._downstream[task_id])

    def _reachable_data_path(self, start: str, target: str) -> bool:
        """Return True if ``target`` is reachable from ``start`` along DATA edges."""
        seen: set[str] = set()
        queue: deque[str] = deque([start])
        while queue:
            cur = queue.popleft()
            if cur == target:
                return True
            if cur in seen:
                continue
            seen.add(cur)
            for edge in self._downstream[cur]:
                if edge.kind is EdgeKind.DATA and edge.downstream not in seen:
                    queue.append(edge.downstream)
        return False

    def add_edge(self, upstream: str, downstream: str, kind: EdgeKind = EdgeKind.DATA) -> Edge:
        """Add dependency ``upstream -> downstream`` after checking for cycles."""
        self.task(upstream)
        self.task(downstream)
        if upstream == downstream:
            raise CycleDetectedError(f"self-loop on {upstream!r}")

        # BUG: Only checks reachability along EdgeKind.DATA, ignoring CONTROL and FALLBACK edges!
        if kind is EdgeKind.DATA and self._reachable_data_path(downstream, upstream):
            raise CycleDetectedError(f"adding edge {upstream}->{downstream} ({kind.value}) creates a cycle")

        edge = Edge(upstream=upstream, downstream=downstream, kind=kind)
        if edge in self._edges:
            return edge
        self._edges.append(edge)
        self._downstream[upstream].append(edge)
        self._upstream[downstream].append(edge)
        return edge

    def topological_order(self) -> list[str]:
        """Return deterministic topological ordering of all tasks; raise CycleDetectedError on cycles."""
        # BUG: Computes in-degree and traversal using only EdgeKind.DATA edges!
        indeg: dict[str, int] = {tid: 0 for tid in self._tasks}
        for e in self._edges:
            if e.kind is EdgeKind.DATA:
                indeg[e.downstream] += 1

        ready = sorted(tid for tid, deg in indeg.items() if deg == 0)
        order: list[str] = []
        while ready:
            cur = ready.pop(0)
            order.append(cur)
            for e in self._downstream[cur]:
                if e.kind is not EdgeKind.DATA:
                    continue
                indeg[e.downstream] -= 1
                if indeg[e.downstream] == 0:
                    ready.append(e.downstream)
            ready.sort()

        if len(order) != len(self._tasks):
            raise CycleDetectedError("workflow DAG contains a cycle")
        return order

    def has_cycle(self) -> bool:
        try:
            self.topological_order()
            return False
        except CycleDetectedError:
            return True

    def validate(self) -> None:
        self.topological_order()
