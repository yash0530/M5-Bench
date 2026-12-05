#!/usr/bin/env bash
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

cat > src/escrow/ledger.py <<'PYEOF'
"""Multi-account escrow and batch transfer engine with deterministic lock ordering."""

from __future__ import annotations

import threading
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Sequence


class AccountNotFoundError(Exception):
    pass


class InsufficientFundsError(Exception):
    pass


class EscrowError(Exception):
    pass


@dataclass(frozen=True)
class AccountSnapshot:
    account_id: str
    available: int
    escrowed: int


@dataclass(frozen=True)
class EscrowHold:
    hold_id: str
    payer: str
    payee: str
    amount: int
    status: str


class _Account:
    def __init__(self, account_id: str, available: int) -> None:
        self.account_id = account_id
        self.available = available
        self.escrowed = 0
        self.lock = threading.Lock()


class _Hold:
    def __init__(self, hold_id: str, payer: str, payee: str, amount: int) -> None:
        self.hold_id = hold_id
        self.payer = payer
        self.payee = payee
        self.amount = amount
        self.status = "HELD"
        self.lock = threading.Lock()


class EscrowLedger:
    def __init__(self) -> None:
        self._accounts: dict[str, _Account] = {}
        self._holds: dict[str, _Hold] = {}
        self._registry_lock = threading.Lock()

    def create_account(self, account_id: str, initial_balance: int = 0) -> None:
        if initial_balance < 0:
            raise ValueError("initial_balance must be non-negative")
        with self._registry_lock:
            if account_id in self._accounts:
                raise ValueError(f"account {account_id!r} already exists")
            self._accounts[account_id] = _Account(account_id, initial_balance)

    def _get_account_locked(self, account_id: str) -> _Account:
        acc = self._accounts.get(account_id)
        if acc is None:
            raise AccountNotFoundError(account_id)
        return acc

    def deposit(self, account_id: str, amount: int) -> int:
        if amount <= 0:
            raise ValueError("amount must be positive")
        with self._registry_lock:
            acc = self._get_account_locked(account_id)
        with acc.lock:
            acc.available += amount
            return acc.available

    def snapshot(self, account_id: str) -> AccountSnapshot:
        with self._registry_lock:
            acc = self._get_account_locked(account_id)
        with acc.lock:
            return AccountSnapshot(acc.account_id, acc.available, acc.escrowed)

    def total_system_balance(self) -> int:
        with self._registry_lock:
            ordered = [self._accounts[k] for k in sorted(self._accounts)]
            with ExitStack() as stack:
                for acc in ordered:
                    stack.enter_context(acc.lock)
                return sum(acc.available + acc.escrowed for acc in ordered)

    def transfer(self, from_id: str, to_id: str, amount: int) -> None:
        if amount <= 0:
            raise ValueError("amount must be positive")
        if from_id == to_id:
            raise ValueError("from_id and to_id must differ")
        with self._registry_lock:
            src = self._get_account_locked(from_id)
            dst = self._get_account_locked(to_id)
        first, second = sorted((src, dst), key=lambda a: a.account_id)
        with first.lock, second.lock:
            if src.available < amount:
                raise InsufficientFundsError(from_id)
            src.available -= amount
            dst.available += amount

    def batch_transfer(self, legs: Sequence[tuple[str, str, int]]) -> None:
        if not legs:
            return
        ids: set[str] = set()
        for from_id, to_id, amount in legs:
            if amount <= 0:
                raise ValueError("amount must be positive")
            if from_id == to_id:
                raise ValueError("from_id and to_id must differ")
            ids.add(from_id)
            ids.add(to_id)
        with self._registry_lock:
            accounts = {aid: self._get_account_locked(aid) for aid in sorted(ids)}
        with ExitStack() as stack:
            for aid in sorted(accounts):
                stack.enter_context(accounts[aid].lock)
            projected = {aid: acc.available for aid, acc in accounts.items()}
            for from_id, to_id, amount in legs:
                if projected[from_id] < amount:
                    raise InsufficientFundsError(from_id)
                projected[from_id] -= amount
                projected[to_id] += amount
            for aid, acc in accounts.items():
                acc.available = projected[aid]

    def hold_escrow(self, hold_id: str, payer: str, payee: str, amount: int) -> EscrowHold:
        if amount <= 0:
            raise ValueError("amount must be positive")
        if payer == payee:
            raise ValueError("payer and payee must differ")
        with self._registry_lock:
            if hold_id in self._holds:
                raise EscrowError(f"hold {hold_id!r} already exists")
            payer_acc = self._get_account_locked(payer)
            self._get_account_locked(payee)
            with payer_acc.lock:
                if payer_acc.available < amount:
                    raise InsufficientFundsError(payer)
                payer_acc.available -= amount
                payer_acc.escrowed += amount
                hold = _Hold(hold_id, payer, payee, amount)
                self._holds[hold_id] = hold
                return EscrowHold(hold_id, payer, payee, amount, hold.status)

    def release_escrow(self, hold_id: str) -> EscrowHold:
        with self._registry_lock:
            hold = self._holds.get(hold_id)
            if hold is None:
                raise EscrowError(f"unknown hold {hold_id!r}")
            payer_acc = self._get_account_locked(hold.payer)
            payee_acc = self._get_account_locked(hold.payee)
        first, second = sorted((payer_acc, payee_acc), key=lambda a: a.account_id)
        with first.lock, second.lock, hold.lock:
            if hold.status != "HELD":
                raise EscrowError(f"hold {hold_id!r} is already {hold.status}")
            payer_acc.escrowed -= hold.amount
            payee_acc.available += hold.amount
            hold.status = "RELEASED"
            return EscrowHold(hold.hold_id, hold.payer, hold.payee, hold.amount, hold.status)

    def refund_escrow(self, hold_id: str) -> EscrowHold:
        with self._registry_lock:
            hold = self._holds.get(hold_id)
            if hold is None:
                raise EscrowError(f"unknown hold {hold_id!r}")
            payer_acc = self._get_account_locked(hold.payer)
            payee_acc = self._get_account_locked(hold.payee)
        first, second = sorted((payer_acc, payee_acc), key=lambda a: a.account_id)
        with first.lock, second.lock, hold.lock:
            if hold.status != "HELD":
                raise EscrowError(f"hold {hold_id!r} is already {hold.status}")
            payer_acc.escrowed -= hold.amount
            payer_acc.available += hold.amount
            hold.status = "REFUNDED"
            return EscrowHold(hold.hold_id, hold.payer, hold.payee, hold.amount, hold.status)
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for AB-BA deadlock, lost updates, and atomic batch rollback."""

import threading

import pytest

from escrow import EscrowError, EscrowLedger, InsufficientFundsError


def test_bidirectional_transfers_and_deposits_race_free():
    ledger = EscrowLedger()
    ledger.create_account("A", 1000)
    ledger.create_account("B", 1000)
    barrier = threading.Barrier(16)
    errors = []

    def worker(idx: int) -> None:
        try:
            barrier.wait(timeout=4.0)
            src, dst = ("A", "B") if idx % 2 == 0 else ("B", "A")
            for _ in range(40):
                ledger.transfer(src, dst, 1)
                ledger.deposit(src, 1)
        except BaseException as exc:
            errors.append(exc)

    import time

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(16)]
    for t in threads:
        t.start()
    deadline = time.monotonic() + 3.0
    for t in threads:
        t.join(timeout=max(0.0, deadline - time.monotonic()))
    assert not any(t.is_alive() for t in threads), "Deadlock detected in bidirectional transfers"
    assert not errors
    assert ledger.total_system_balance() == 2000 + 16 * 40


def test_batch_rollback_and_escrow_transition_race():
    ledger = EscrowLedger()
    ledger.create_account("A", 100)
    ledger.create_account("B", 50)
    with pytest.raises(InsufficientFundsError):
        ledger.batch_transfer([("A", "B", 60), ("A", "B", 60)])
    assert ledger.snapshot("A").available == 100
    assert ledger.snapshot("B").available == 50

    ledger.hold_escrow("h1", "A", "B", 40)
    barrier = threading.Barrier(2)
    results = []
    lock = threading.Lock()

    def run_op(op):
        barrier.wait(timeout=3.0)
        try:
            res = op("h1")
            with lock:
                results.append(res.status)
        except EscrowError:
            with lock:
                results.append("ERR")

    t1 = threading.Thread(target=run_op, args=(ledger.release_escrow,), daemon=True)
    t2 = threading.Thread(target=run_op, args=(ledger.refund_escrow,), daemon=True)
    t1.start()
    t2.start()
    t1.join(timeout=4.0)
    t2.join(timeout=4.0)
    assert sorted(results) in (["ERR", "REFUNDED"], ["ERR", "RELEASED"])
PYEOF
