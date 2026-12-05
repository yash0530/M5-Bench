# crdtdoc — LWW-Element-Set & Causal RGA Text Document CRDT

You are working in the `crdtdoc` repository (current directory), a greenfield
Python library implementing a collaborative document CRDT combining an
LWW-Element-Set (for tags) and a causal Replicated Growable Array (RGA) for
ordered text sequences.

## Task

Read `README.md` for the complete specification of `HEAD_ID`, `InsertOp`,
`DeleteOp`, `TagOp`, `LWWElementSet`, `RGASequence`, and `CollaborativeDocument`.

Currently `src/crdtdoc/crdt.py` contains only typed stubs raising
`NotImplementedError`. Implement the full CRDT engine in Python 3.12 stdlib
only, paying careful attention to:

1. **LWW-Element-Set (`LWWElementSet`)**:
   - Componentwise max join on `(clock, replica_id)` add/remove stamps.
   - Deterministic tie-breaking (`add_stamp > remove_stamp` — remove-wins on
     exact timestamp/replica tie).
2. **Causal RGA Sequence (`RGASequence`)**:
   - Siblings sharing the same `after_id` are ordered descending by `op_id`
     `(clock, replica_id)` (larger `op_id` precedes smaller `op_id`), traversed
     in iterative pre-order DFS from `HEAD_ID = (0, "")` (avoiding Python
     recursion limits on long documents).
   - **Out-of-order causal buffering**: `InsertOp` or `DeleteOp` arriving before
     its `after_id` / `target_id` is buffered cleanly and drained automatically
     once dependencies arrive (or during `merge()`).
   - **Idempotence, commutativity, associativity**: duplicate ops and repeated
     merges are strict no-ops; any permutation of causally complete ops or merge
     tree yields identical converged state.
3. **Collaborative Document (`CollaborativeDocument`)**:
   - Maintains Lamport clock across local `insert`, `delete`, `add_tag`,
     `remove_tag`, remote `apply_op`, and state-based `merge`.

## What to do

1. Implement `src/crdtdoc/crdt.py` (using Python 3.12 stdlib only).
2. Add a regression test file under `tests/` (e.g., `tests/test_regression.py`)
   that **fails on the initial skeleton** and **passes with your implementation**,
   exercising the public `crdtdoc` API only.

## Constraints

- Do not modify `pyproject.toml`, `README.md`, or `tests/test_smoke.py`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
