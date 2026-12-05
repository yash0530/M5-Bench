"""Stub interface for LWW-Element-Set + causal RGA document CRDT."""

from __future__ import annotations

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
        raise NotImplementedError("LWWElementSet.__init__ is not yet implemented")

    def add(self, element: str, stamp: OpID) -> None:
        raise NotImplementedError("LWWElementSet.add is not yet implemented")

    def remove(self, element: str, stamp: OpID) -> None:
        raise NotImplementedError("LWWElementSet.remove is not yet implemented")

    def contains(self, element: str) -> bool:
        raise NotImplementedError("LWWElementSet.contains is not yet implemented")

    def elements(self) -> frozenset[str]:
        raise NotImplementedError("LWWElementSet.elements is not yet implemented")

    def merge(self, other: "LWWElementSet") -> "LWWElementSet":
        raise NotImplementedError("LWWElementSet.merge is not yet implemented")


class RGASequence:
    """Causal Replicated Growable Array (RGA) text sequence CRDT."""

    def __init__(self) -> None:
        raise NotImplementedError("RGASequence.__init__ is not yet implemented")

    def apply_insert(self, op: InsertOp) -> bool:
        raise NotImplementedError("RGASequence.apply_insert is not yet implemented")

    def apply_delete(self, op: DeleteOp) -> bool:
        raise NotImplementedError("RGASequence.apply_delete is not yet implemented")

    def visible_ids(self) -> list[OpID]:
        raise NotImplementedError("RGASequence.visible_ids is not yet implemented")

    def text(self) -> str:
        raise NotImplementedError("RGASequence.text is not yet implemented")

    def pending_count(self) -> int:
        raise NotImplementedError("RGASequence.pending_count is not yet implemented")

    def merge(self, other: "RGASequence") -> "RGASequence":
        raise NotImplementedError("RGASequence.merge is not yet implemented")


class CollaborativeDocument:
    """Collaborative document combining causal RGA text and LWW-Element-Set tags."""

    def __init__(self, replica_id: str) -> None:
        raise NotImplementedError("CollaborativeDocument.__init__ is not yet implemented")

    def insert(self, pos: int, text: str) -> list[InsertOp]:
        raise NotImplementedError("CollaborativeDocument.insert is not yet implemented")

    def delete(self, pos: int, length: int = 1) -> list[DeleteOp]:
        raise NotImplementedError("CollaborativeDocument.delete is not yet implemented")

    def add_tag(self, tag: str) -> TagOp:
        raise NotImplementedError("CollaborativeDocument.add_tag is not yet implemented")

    def remove_tag(self, tag: str) -> TagOp:
        raise NotImplementedError("CollaborativeDocument.remove_tag is not yet implemented")

    def apply_op(self, op: InsertOp | DeleteOp | TagOp) -> bool:
        raise NotImplementedError("CollaborativeDocument.apply_op is not yet implemented")

    def merge(self, other: "CollaborativeDocument") -> "CollaborativeDocument":
        raise NotImplementedError("CollaborativeDocument.merge is not yet implemented")

    def text(self) -> str:
        raise NotImplementedError("CollaborativeDocument.text is not yet implemented")

    def tags(self) -> frozenset[str]:
        raise NotImplementedError("CollaborativeDocument.tags is not yet implemented")

    def pending_count(self) -> int:
        raise NotImplementedError("CollaborativeDocument.pending_count is not yet implemented")
