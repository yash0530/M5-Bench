"""Public smoke tests for crdtdoc."""

from crdtdoc import CollaborativeDocument


def test_smoke_concurrent_insert_and_tags():
    a = CollaborativeDocument("a")
    b = CollaborativeDocument("b")

    ops_a = a.insert(0, "hi")
    ops_b = b.insert(0, "yo")
    tag_a = a.add_tag("draft")

    for op in ops_a + [tag_a]:
        b.apply_op(op)
    for op in ops_b:
        a.apply_op(op)

    assert a.text() == b.text()
    assert a.tags() == frozenset({"draft"})
    assert b.tags() == frozenset({"draft"})
