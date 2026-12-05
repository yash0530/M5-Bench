#!/usr/bin/env bash
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

cat > src/crdtdoc/crdt.py <<'PYEOF'
"""LWW-Element-Set + causal RGA document CRDT."""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass

OpID = tuple[int, str]
HEAD_ID: OpID = (0, "")


@dataclass(frozen=True)
class InsertOp:
    op_id: OpID
    after_id: OpID
    value: str


@dataclass(frozen=True)
class DeleteOp:
    op_id: OpID
    target_id: OpID


@dataclass(frozen=True)
class TagOp:
    op_id: OpID
    tag: str
    present: bool


class LWWElementSet:
    """Last-Writer-Wins Element-Set CRDT (remove-wins on exact tie)."""

    def __init__(self) -> None:
        self._add: dict[str, OpID] = {}
        self._remove: dict[str, OpID] = {}

    def add(self, element: str, stamp: OpID) -> None:
        prev = self._add.get(element)
        if prev is None or stamp > prev:
            self._add[element] = stamp

    def remove(self, element: str, stamp: OpID) -> None:
        prev = self._remove.get(element)
        if prev is None or stamp > prev:
            self._remove[element] = stamp

    def contains(self, element: str) -> bool:
        a = self._add.get(element)
        if a is None:
            return False
        r = self._remove.get(element)
        return r is None or a > r

    def elements(self) -> frozenset[str]:
        return frozenset(el for el in self._add if self.contains(el))

    def merge(self, other: "LWWElementSet") -> "LWWElementSet":
        out = LWWElementSet()
        for el in set(self._add) | set(other._add):
            a1 = self._add.get(el)
            a2 = other._add.get(el)
            out._add[el] = a1 if a2 is None else (a2 if a1 is None else max(a1, a2))
        for el in set(self._remove) | set(other._remove):
            r1 = self._remove.get(el)
            r2 = other._remove.get(el)
            out._remove[el] = r1 if r2 is None else (r2 if r1 is None else max(r1, r2))
        return out


class RGASequence:
    """Causal Replicated Growable Array (RGA) text sequence CRDT."""

    def __init__(self) -> None:
        self._nodes: dict[OpID, InsertOp] = {}
        self._children: dict[OpID, list[OpID]] = defaultdict(list)
        self._tombstones: set[OpID] = set()
        self._pending_inserts: dict[OpID, InsertOp] = {}
        self._pending_by_after: dict[OpID, list[InsertOp]] = defaultdict(list)
        self._pending_deletes: dict[OpID, DeleteOp] = {}

    def _integrate_node(self, op: InsertOp) -> None:
        self._nodes[op.op_id] = op
        kids = self._children[op.after_id]
        kids.append(op.op_id)
        kids.sort(reverse=True)

    def _drain_from(self, seeds: list[OpID]) -> None:
        q: deque[OpID] = deque(seeds)
        while q:
            nid = q.popleft()
            if nid in self._pending_deletes:
                self._pending_deletes.pop(nid)
                self._tombstones.add(nid)
            waiting = self._pending_by_after.pop(nid, None)
            if waiting:
                for child_op in waiting:
                    self._pending_inserts.pop(child_op.op_id, None)
                    if child_op.op_id not in self._nodes:
                        self._integrate_node(child_op)
                        q.append(child_op.op_id)

    def apply_insert(self, op: InsertOp) -> bool:
        if op.op_id <= HEAD_ID or not op.op_id[1]:
            raise ValueError(f"invalid op_id: {op.op_id!r}")
        if len(op.value) != 1:
            raise ValueError(f"InsertOp.value must be a 1-character string, got {op.value!r}")
        if op.op_id in self._nodes or op.op_id in self._pending_inserts:
            return False

        if op.after_id == HEAD_ID or op.after_id in self._nodes:
            self._integrate_node(op)
            self._drain_from([op.op_id])
            return True

        self._pending_inserts[op.op_id] = op
        self._pending_by_after[op.after_id].append(op)
        return True

    def apply_delete(self, op: DeleteOp) -> bool:
        if op.target_id <= HEAD_ID:
            raise ValueError(f"invalid target_id: {op.target_id!r}")
        if op.target_id in self._tombstones or op.target_id in self._pending_deletes:
            return False
        if op.target_id in self._nodes:
            self._tombstones.add(op.target_id)
            return True
        self._pending_deletes[op.target_id] = op
        return True

    def _ordered_ids(self) -> list[OpID]:
        out: list[OpID] = []
        stack: list[OpID] = list(reversed(self._children.get(HEAD_ID, ())))
        while stack:
            nid = stack.pop()
            out.append(nid)
            kids = self._children.get(nid)
            if kids:
                stack.extend(reversed(kids))
        return out

    def visible_ids(self) -> list[OpID]:
        return [nid for nid in self._ordered_ids() if nid not in self._tombstones]

    def text(self) -> str:
        return "".join(self._nodes[nid].value for nid in self.visible_ids())

    def pending_count(self) -> int:
        return len(self._pending_inserts) + len(self._pending_deletes)

    def merge(self, other: "RGASequence") -> "RGASequence":
        out = RGASequence()
        out._nodes = dict(self._nodes)
        out._nodes.update(other._nodes)
        out._tombstones = set(self._tombstones) | set(other._tombstones)

        for op in out._nodes.values():
            out._children[op.after_id].append(op.op_id)
        for kids in out._children.values():
            kids.sort(reverse=True)

        for op_id, op in self._pending_inserts.items():
            if op_id not in out._nodes:
                out._pending_inserts[op_id] = op
        for op_id, op in other._pending_inserts.items():
            if op_id not in out._nodes and op_id not in out._pending_inserts:
                out._pending_inserts[op_id] = op
        for op in out._pending_inserts.values():
            out._pending_by_after[op.after_id].append(op)

        for tid, dop in self._pending_deletes.items():
            if tid not in out._tombstones:
                out._pending_deletes[tid] = dop
        for tid, dop in other._pending_deletes.items():
            if tid not in out._tombstones and tid not in out._pending_deletes:
                out._pending_deletes[tid] = dop

        seeds = [
            nid
            for nid in out._nodes
            if nid in out._pending_by_after or nid in out._pending_deletes
        ]
        if seeds:
            out._drain_from(seeds)
        return out


class CollaborativeDocument:
    """Collaborative document combining causal RGA text and LWW-Element-Set tags."""

    def __init__(self, replica_id: str) -> None:
        if not isinstance(replica_id, str) or not replica_id:
            raise ValueError("replica_id must be a non-empty string")
        self.replica_id = replica_id
        self.clock = 0
        self.rga = RGASequence()
        self.tag_set = LWWElementSet()
        self._seen_tag_ops: set[tuple[OpID, str, bool]] = set()

    def insert(self, pos: int, text: str) -> list[InsertOp]:
        vis = self.rga.visible_ids()
        if pos < 0 or pos > len(vis):
            raise IndexError(f"insert position {pos} out of range [0, {len(vis)}]")
        after_id: OpID = HEAD_ID if pos == 0 else vis[pos - 1]
        ops: list[InsertOp] = []
        for ch in text:
            self.clock += 1
            op = InsertOp(op_id=(self.clock, self.replica_id), after_id=after_id, value=ch)
            self.rga.apply_insert(op)
            ops.append(op)
            after_id = op.op_id
        return ops

    def delete(self, pos: int, length: int = 1) -> list[DeleteOp]:
        if length < 0:
            raise ValueError("length must be >= 0")
        vis = self.rga.visible_ids()
        if pos < 0 or pos + length > len(vis):
            raise IndexError(f"delete range [{pos}, {pos + length}) out of range [0, {len(vis)}]")
        ops: list[DeleteOp] = []
        for target_id in vis[pos : pos + length]:
            self.clock += 1
            op = DeleteOp(op_id=(self.clock, self.replica_id), target_id=target_id)
            self.rga.apply_delete(op)
            ops.append(op)
        return ops

    def add_tag(self, tag: str) -> TagOp:
        self.clock += 1
        op = TagOp(op_id=(self.clock, self.replica_id), tag=tag, present=True)
        self.apply_op(op)
        return op

    def remove_tag(self, tag: str) -> TagOp:
        self.clock += 1
        op = TagOp(op_id=(self.clock, self.replica_id), tag=tag, present=False)
        self.apply_op(op)
        return op

    def apply_op(self, op: InsertOp | DeleteOp | TagOp) -> bool:
        self.clock = max(self.clock, op.op_id[0])
        if isinstance(op, InsertOp):
            return self.rga.apply_insert(op)
        if isinstance(op, DeleteOp):
            return self.rga.apply_delete(op)
        if isinstance(op, TagOp):
            key = (op.op_id, op.tag, op.present)
            if key in self._seen_tag_ops:
                return False
            self._seen_tag_ops.add(key)
            if op.present:
                self.tag_set.add(op.tag, op.op_id)
            else:
                self.tag_set.remove(op.tag, op.op_id)
            return True
        raise TypeError(f"unsupported op type: {type(op).__name__}")

    def merge(self, other: "CollaborativeDocument") -> "CollaborativeDocument":
        out = CollaborativeDocument(self.replica_id)
        out.clock = max(self.clock, other.clock)
        out.rga = self.rga.merge(other.rga)
        out.tag_set = self.tag_set.merge(other.tag_set)
        out._seen_tag_ops = set(self._seen_tag_ops) | set(other._seen_tag_ops)
        return out

    def text(self) -> str:
        return self.rga.text()

    def tags(self) -> frozenset[str]:
        return self.tag_set.elements()

    def pending_count(self) -> int:
        return self.rga.pending_count()
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for causal out-of-order delivery, CRDT laws, and LWW tie-breaking."""

from crdtdoc import HEAD_ID, CollaborativeDocument, DeleteOp, InsertOp, LWWElementSet


def test_out_of_order_causal_buffering_and_idempotence():
    doc = CollaborativeDocument("r1")
    op1 = InsertOp((1, "a"), HEAD_ID, "A")
    op2 = InsertOp((2, "a"), (1, "a"), "B")
    del1 = DeleteOp((3, "b"), (1, "a"))

    # Deliver delete and child insert BEFORE parent insert
    assert doc.apply_op(del1) is True
    assert doc.apply_op(op2) is True
    assert doc.pending_count() == 2
    assert doc.text() == ""

    # Duplicate delivery is idempotent
    assert doc.apply_op(op2) is False
    assert doc.apply_op(del1) is False

    # Parent insert arrives -> drains both op2 and del1
    assert doc.apply_op(op1) is True
    assert doc.pending_count() == 0
    assert doc.text() == "B"


def test_lww_tie_breaking_and_merge_commutativity():
    s1 = LWWElementSet()
    s2 = LWWElementSet()
    s1.add("x", (5, "r1"))
    s2.remove("x", (5, "r1"))  # Exact tie -> remove wins
    assert not s1.merge(s2).contains("x")
    assert not s2.merge(s1).contains("x")

    s3 = LWWElementSet()
    s3.add("x", (5, "r2"))  # (5, "r2") > (5, "r1") -> add wins
    assert s2.merge(s3).contains("x")
    assert s3.merge(s2).contains("x")
PYEOF
