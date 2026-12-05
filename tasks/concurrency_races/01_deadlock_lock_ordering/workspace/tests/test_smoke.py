"""Public smoke tests for escrow (single-threaded happy path)."""

from escrow import EscrowLedger


def test_basic_transfer_and_batch():
    ledger = EscrowLedger()
    ledger.create_account("alice", 100)
    ledger.create_account("bob", 50)
    ledger.create_account("carol", 0)

    assert ledger.deposit("alice", 25) == 125
    ledger.transfer("alice", "bob", 25)
    ledger.batch_transfer([("bob", "carol", 40), ("alice", "carol", 10)])

    assert ledger.snapshot("alice").available == 90
    assert ledger.snapshot("bob").available == 35
    assert ledger.snapshot("carol").available == 50
    assert ledger.total_system_balance() == 175


def test_basic_escrow_release_and_refund():
    ledger = EscrowLedger()
    ledger.create_account("buyer", 200)
    ledger.create_account("seller", 10)

    h1 = ledger.hold_escrow("h1", "buyer", "seller", 60)
    assert h1.status == "HELD"
    assert ledger.snapshot("buyer").available == 140
    assert ledger.snapshot("buyer").escrowed == 60

    r1 = ledger.release_escrow("h1")
    assert r1.status == "RELEASED"
    assert ledger.snapshot("buyer").escrowed == 0
    assert ledger.snapshot("seller").available == 70

    ledger.hold_escrow("h2", "buyer", "seller", 40)
    r2 = ledger.refund_escrow("h2")
    assert r2.status == "REFUNDED"
    assert ledger.snapshot("buyer").available == 140
    assert ledger.total_system_balance() == 210
