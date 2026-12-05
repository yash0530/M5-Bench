# crdtdoc

LWW-Element-Set + causal RGA (Replicated Growable Array) document CRDT.

## Identifiers & Operations

* `OpID = tuple[int, str]` — `(clock, replica_id)` ordered lexicographically.
  Valid operation IDs have `clock >= 1` and non-empty `replica_id`.
* `HEAD_ID: OpID = (0, "")` — virtual root anchor preceding all characters.
* `@dataclass(frozen=True) class InsertOp`:
  * `op_id: tuple[int, str]`
  * `after_id: tuple[int, str]` (`HEAD_ID` or an existing character's `op_id`)
  * `value: str` (single character, `len(value) == 1`)
* `@dataclass(frozen=True) class DeleteOp`:
  * `op_id: tuple[int, str]`
  * `target_id: tuple[int, str]`
* `@dataclass(frozen=True) class TagOp`:
  * `op_id: tuple[int, str]`
  * `tag: str`
  * `present: bool` (`True` for add, `False` for remove)

## `LWWElementSet`

* `add(self, element: str, stamp: tuple[int, str]) -> None`
  Records `add_stamps[element] = max(old, stamp)`.
* `remove(self, element: str, stamp: tuple[int, str]) -> None`
  Records `remove_stamps[element] = max(old, stamp)`.
* `contains(self, element: str) -> bool`
  Returns `True` iff `element` has an add stamp strictly greater than its
  remove stamp (`add_stamp > remove_stamp`; exact ties favor remove).
* `elements(self) -> frozenset[str]`
  Returns all currently present elements.
* `merge(self, other: LWWElementSet) -> LWWElementSet`
  Pure CvRDT join taking componentwise `max` of `add_stamps` and `remove_stamps`.

## `RGASequence`

* `apply_insert(self, op: InsertOp) -> bool`
  * Validates `op.op_id > HEAD_ID` and `len(op.value) == 1` (else `ValueError`).
  * Returns `False` if `op.op_id` was already integrated or already buffered.
  * If `op.after_id != HEAD_ID` and `op.after_id` is not yet integrated, buffers
    `op` in pending causal buffer and returns `True`.
  * Otherwise integrates `op` under `op.after_id` and drains any newly-ready
    pending inserts/deletes, returning `True`.
* `apply_delete(self, op: DeleteOp) -> bool`
  * Returns `False` if `op.target_id` is already tombstoned or already buffered
    for deletion.
  * If `op.target_id` is not yet integrated, buffers `op` in pending deletes and
    returns `True`.
  * Otherwise tombstones `op.target_id` and returns `True`.
* `visible_ids(self) -> list[tuple[int, str]]`
  Iterative pre-order DFS from `HEAD_ID`, visiting each parent's children in
  **descending** `op_id` order (larger `op_id` comes earlier), excluding
  tombstoned nodes.
* `text(self) -> str`
  Joins characters corresponding to `visible_ids()`.
* `pending_count(self) -> int`
  Number of buffered out-of-order inserts + deletes waiting for dependencies.
* `merge(self, other: RGASequence) -> RGASequence`
  Pure CvRDT join uniting integrated nodes, tombstones, and pending ops, then
  draining all newly satisfied pending ops.

## `CollaborativeDocument`

* `__init__(self, replica_id: str)` (`replica_id` must be non-empty `str`, else `ValueError`).
* Attributes/properties: `replica_id: str`, `clock: int`, `rga: RGASequence`, `tag_set: LWWElementSet`.
* `insert(self, pos: int, text: str) -> list[InsertOp]`
  Inserts `text` at visible index `pos` (`0 <= pos <= len(self.text())`, else
  `IndexError`), advancing `self.clock` by 1 per character.
* `delete(self, pos: int, length: int = 1) -> list[DeleteOp]`
  Deletes `length` visible characters starting at `pos` (`length >= 0` else
  `ValueError`; `0 <= pos` and `pos + length <= len(self.text())` else `IndexError`),
  advancing `self.clock` by 1 per deleted character.
* `add_tag(self, tag: str) -> TagOp` / `remove_tag(self, tag: str) -> TagOp`
  Advances `self.clock` by 1 and applies a `TagOp` to `tag_set`.
* `apply_op(self, op: InsertOp | DeleteOp | TagOp) -> bool`
  Updates `self.clock = max(self.clock, op.op_id[0])` and applies `op`
  idempotently (returning `False` on duplicate op).
* `merge(self, other: CollaborativeDocument) -> CollaborativeDocument`
  Pure join returning a new `CollaborativeDocument(self.replica_id)` with
  `clock = max(self.clock, other.clock)`, merged `rga`, and merged `tag_set`.
* `text() -> str`, `tags() -> frozenset[str]`, `pending_count() -> int`.
