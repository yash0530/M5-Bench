"""Hidden CRDT algebraic, causal buffering, and 500-op partition fuzz tests."""

from __future__ import annotations

import random

from crdtdoc import (
    HEAD_ID,
    CollaborativeDocument,
    DeleteOp,
    InsertOp,
    LWWElementSet,
    RGASequence,
)


def test_lww_element_set_algebraic_and_tie_breaking():
    a = LWWElementSet()
    b = LWWElementSet()
    c = LWWElementSet()

    a.add("alpha", (1, "n1"))
    a.add("beta", (2, "n1"))
    b.remove("alpha", (1, "n1"))  # exact tie -> remove wins
    b.remove("beta", (2, "n0"))   # (2, "n1") > (2, "n0") -> add wins
    c.add("gamma", (3, "n2"))
    c.remove("beta", (3, "n1"))   # (3, "n1") > (2, "n1") -> remove wins

    ab = a.merge(b)
    ba = b.merge(a)
    assert ab.elements() == ba.elements() == frozenset({"beta"})

    # Associativity & idempotence
    left = (a.merge(b)).merge(c)
    right = a.merge(b.merge(c))
    assert left.elements() == right.elements() == frozenset({"gamma"})
    assert left.merge(left).elements() == left.elements()


def test_rga_reverse_chain_no_recursion_limit_and_concurrent_ties():
    # Deliver a 1500-char chain completely in reverse order -> tests iterative DFS + O(n) drain
    seq = RGASequence()
    ops = []
    prev = HEAD_ID
    for i in range(1, 1501):
        op_id = (i, "r1")
        ops.append(InsertOp(op_id, prev, chr(ord("a") + (i % 26))))
        prev = op_id

    for op in reversed(ops[1:]):
        assert seq.apply_insert(op) is True
    assert seq.pending_count() == 1499
    assert seq.text() == ""

    assert seq.apply_insert(ops[0]) is True
    assert seq.pending_count() == 0
    assert len(seq.text()) == 1500

    # Concurrent inserts at HEAD_ID tie-broken deterministically (larger op_id first)
    d1 = CollaborativeDocument("a")
    d2 = CollaborativeDocument("b")
    ops1 = d1.insert(0, "left")
    ops2 = d2.insert(0, "right")
    for op in ops2:
        d1.apply_op(op)
    for op in ops1:
        d2.apply_op(op)
    assert d1.text() == d2.text() == "rightleft"


def test_500_op_randomized_partition_out_of_order_fuzzing():
    rng = random.Random(202604)
    replicas = [CollaborativeDocument(f"r{i}") for i in range(4)]
    all_ops = []

    # Phase 1: Partitioned local + partial-gossip edits (500 ops total)
    for step in range(500):
        idx = rng.randrange(4)
        rep = replicas[idx]
        cur_len = len(rep.text())
        choice = rng.random()

        if choice < 0.55 or cur_len == 0:
            pos = rng.randint(0, cur_len)
            ch = rng.choice("abcdefghijklmnopqrstuvwxyz012345")
            all_ops.extend(rep.insert(pos, ch))
        elif choice < 0.80:
            pos = rng.randint(0, cur_len - 1)
            all_ops.extend(rep.delete(pos, 1))
        elif choice < 0.90:
            all_ops.append(rep.add_tag(f"t{rng.randint(0, 5)}"))
        else:
            all_ops.append(rep.remove_tag(f"t{rng.randint(0, 5)}"))

        # Simulate partitioned gossip: (r0 <-> r1) and (r2 <-> r3) only during partition
        if step % 15 == 0 and all_ops:
            partner_idx = idx ^ 1
            sample_op = rng.choice(all_ops)
            # Only deliver within partition half
            if (idx < 2) == (partner_idx < 2):
                replicas[partner_idx].apply_op(sample_op)

    # Phase 2: Heal partitions via two independent shuffled + duplicated op replays
    replay_a = CollaborativeDocument("replay_a")
    replay_b = CollaborativeDocument("replay_b")

    stream_a = list(all_ops) + rng.choices(all_ops, k=120)
    stream_b = list(all_ops) + rng.choices(all_ops, k=120)
    rng.shuffle(stream_a)
    rng.shuffle(stream_b)

    for op in stream_a:
        replay_a.apply_op(op)
    for op in stream_b:
        replay_b.apply_op(op)

    assert replay_a.pending_count() == 0
    assert replay_b.pending_count() == 0
    assert replay_a.text() == replay_b.text()
    assert replay_a.tags() == replay_b.tags()

    # Phase 3: State-based merge commutativity & associativity across all 4 partitioned replicas
    fwd = replicas[0].merge(replicas[1]).merge(replicas[2]).merge(replicas[3])
    rev = replicas[3].merge(replicas[2]).merge(replicas[1]).merge(replicas[0])
    assoc = (replicas[0].merge(replicas[1])).merge(replicas[2].merge(replicas[3]))

    for doc in (fwd, rev, assoc):
        assert doc.pending_count() == 0
        assert doc.text() == replay_a.text()
        assert doc.tags() == replay_a.tags()

    # Idempotence check
    assert fwd.merge(fwd).text() == fwd.text()
    assert fwd.merge(fwd).tags() == fwd.tags()
