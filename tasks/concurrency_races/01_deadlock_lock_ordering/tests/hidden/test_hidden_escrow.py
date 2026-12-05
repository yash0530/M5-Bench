"""Hidden 32-thread stress, deadlock, atomicity, and escrow race tests."""

import random
import threading
import time

import pytest

from escrow import (
    AccountNotFoundError,
    EscrowError,
    EscrowLedger,
    InsufficientFundsError,
)


def _run_threads(targets, *, timeout: float = 3.0) -> list[BaseException]:
    errors: list[BaseException] = []
    err_lock = threading.Lock()
    barrier = threading.Barrier(len(targets))

    def wrapper(fn):
        try:
            barrier.wait(timeout=timeout)
            fn()
        except BaseException as exc:
            with err_lock:
                errors.append(exc)

    threads = [threading.Thread(target=wrapper, args=(fn,), daemon=True) for fn in targets]
    for t in threads:
        t.start()
    deadline = time.monotonic() + timeout
    for t in threads:
        remaining = max(0.0, deadline - time.monotonic())
        t.join(timeout=remaining)
    alive = [t for t in threads if t.is_alive()]
    if alive:
        pytest.fail(f"Deadlock detected: {len(alive)}/{len(threads)} threads did not finish within {timeout}s")
    return errors


def test_bidirectional_32_thread_no_deadlock_and_conservation():
    ledger = EscrowLedger()
    ledger.create_account("A", 10_000)
    ledger.create_account("B", 10_000)

    def worker(idx: int) -> None:
        src, dst = ("A", "B") if idx % 2 == 0 else ("B", "A")
        for _ in range(150):
            try:
                ledger.transfer(src, dst, 3)
            except InsufficientFundsError:
                pass

    errs = _run_threads([lambda i=i: worker(i) for i in range(32)], timeout=3.0)
    assert not errs, f"Unexpected exceptions: {errs}"
    assert ledger.total_system_balance() == 20_000
    a = ledger.snapshot("A")
    b = ledger.snapshot("B")
    assert a.available >= 0 and b.available >= 0
    assert a.available + b.available == 20_000


def test_concurrent_deposits_no_lost_updates():
    ledger = EscrowLedger()
    ledger.create_account("vault", 0)

    def worker() -> None:
        for _ in range(100):
            ledger.deposit("vault", 1)

    errs = _run_threads([worker for _ in range(32)], timeout=3.0)
    assert not errs
    assert ledger.snapshot("vault").available == 3200
    assert ledger.total_system_balance() == 3200


def test_cyclic_32_thread_batch_transfers_and_snapshot_invariants():
    ledger = EscrowLedger()
    accounts = [f"acct_{i}" for i in range(6)]
    for aid in accounts:
        ledger.create_account(aid, 5_000)

    stop = threading.Event()
    observer_violations: list[int] = []

    def observer() -> None:
        while not stop.is_set():
            tot = ledger.total_system_balance()
            if tot != 30_000:
                observer_violations.append(tot)
                break

    obs_thread = threading.Thread(target=observer, daemon=True)
    obs_thread.start()

    def worker(tid: int) -> None:
        rng = random.Random(1000 + tid)
        for _ in range(80):
            # Include cyclic and duplicate-account legs to stress lock sorting/dedup.
            a, b, c = rng.sample(accounts, 3)
            legs = [(a, b, 10), (b, c, 7), (c, a, 5), (a, c, 4)]
            try:
                ledger.batch_transfer(legs)
            except InsufficientFundsError:
                pass

    try:
        errs = _run_threads([lambda i=i: worker(i) for i in range(32)], timeout=3.0)
    finally:
        stop.set()
        obs_thread.join(timeout=2.0)

    assert not errs
    assert not observer_violations, f"Torn total_system_balance observed: {observer_violations}"
    assert ledger.total_system_balance() == 30_000
    for aid in accounts:
        assert ledger.snapshot(aid).available >= 0


def test_batch_transfer_atomic_rollback_on_late_failure():
    ledger = EscrowLedger()
    ledger.create_account("A", 100)
    ledger.create_account("B", 50)
    ledger.create_account("C", 10)

    # Cumulative debit on A (60 + 60 > 100) must fail atomically with zero side effects.
    with pytest.raises(InsufficientFundsError):
        ledger.batch_transfer([("A", "B", 60), ("B", "C", 20), ("A", "C", 60)])

    assert ledger.snapshot("A").available == 100
    assert ledger.snapshot("B").available == 50
    assert ledger.snapshot("C").available == 10

    # Missing account on later leg must also roll back completely.
    with pytest.raises(AccountNotFoundError):
        ledger.batch_transfer([("A", "B", 25), ("B", "missing", 10)])

    assert ledger.snapshot("A").available == 100
    assert ledger.snapshot("B").available == 50

    # Sequential dependency within batch where B receives funds before sending should succeed.
    ledger.batch_transfer([("A", "B", 80), ("B", "C", 120)])
    assert ledger.snapshot("A").available == 20
    assert ledger.snapshot("B").available == 10
    assert ledger.snapshot("C").available == 130


def test_concurrent_release_vs_refund_race_has_single_winner():
    ledger = EscrowLedger()
    ledger.create_account("payer", 10_000)
    ledger.create_account("payee", 0)

    for round_idx in range(40):
        hid = f"hold-{round_idx}"
        ledger.hold_escrow(hid, "payer", "payee", 100)

        outcomes: list[str] = []
        out_lock = threading.Lock()

        def try_release(h=hid):
            try:
                res = ledger.release_escrow(h)
                with out_lock:
                    outcomes.append(res.status)
            except EscrowError:
                with out_lock:
                    outcomes.append("ERR")

        def try_refund(h=hid):
            try:
                res = ledger.refund_escrow(h)
                with out_lock:
                    outcomes.append(res.status)
            except EscrowError:
                with out_lock:
                    outcomes.append("ERR")

        # Launch 4 contenders (2 release, 2 refund) simultaneously per hold.
        errs = _run_threads([try_release, try_refund, try_release, try_refund], timeout=5.0)
        assert not errs
        winners = [o for o in outcomes if o != "ERR"]
        assert len(winners) == 1, f"Expected exactly 1 winner for {hid}, got {outcomes}"
        assert outcomes.count("ERR") == 3

    assert ledger.snapshot("payer").escrowed == 0
    assert ledger.total_system_balance() == 10_000
