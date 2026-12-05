"""Multi-account escrow and batch transfer engine (buggy initial version)."""

from __future__ import annotations

import threading
import time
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

    def _get_account(self, account_id: str) -> _Account:
        acc = self._accounts.get(account_id)
        if acc is None:
            raise AccountNotFoundError(account_id)
        return acc

    def deposit(self, account_id: str, amount: int) -> int:
        if amount <= 0:
            raise ValueError("amount must be positive")
        acc = self._get_account(account_id)
        # Bug: unlocked read-modify-write causes lost updates under contention.
        cur = acc.available
        time.sleep(0.0001)
        acc.available = cur + amount
        return acc.available

    def snapshot(self, account_id: str) -> AccountSnapshot:
        acc = self._get_account(account_id)
        return AccountSnapshot(acc.account_id, acc.available, acc.escrowed)

    def total_system_balance(self) -> int:
        # Bug: reads balances without locking all accounts consistently.
        return sum(acc.available + acc.escrowed for acc in list(self._accounts.values()))

    def transfer(self, from_id: str, to_id: str, amount: int) -> None:
        if amount <= 0:
            raise ValueError("amount must be positive")
        if from_id == to_id:
            raise ValueError("from_id and to_id must differ")
        src = self._get_account(from_id)
        dst = self._get_account(to_id)
        # Bug: AB-BA lock order follows caller arguments instead of sorted IDs.
        with src.lock:
            time.sleep(0.0001)
            with dst.lock:
                if src.available < amount:
                    raise InsufficientFundsError(from_id)
                src.available -= amount
                dst.available += amount

    def batch_transfer(self, legs: Sequence[tuple[str, str, int]]) -> None:
        if not legs:
            return
        # Bug: executes legs one-by-one without global lock order or atomic rollback.
        for from_id, to_id, amount in legs:
            self.transfer(from_id, to_id, amount)

    def hold_escrow(self, hold_id: str, payer: str, payee: str, amount: int) -> EscrowHold:
        if amount <= 0:
            raise ValueError("amount must be positive")
        if payer == payee:
            raise ValueError("payer and payee must differ")
        with self._registry_lock:
            if hold_id in self._holds:
                raise EscrowError(f"hold {hold_id!r} already exists")
            payer_acc = self._get_account(payer)
            self._get_account(payee)
            with payer_acc.lock:
                if payer_acc.available < amount:
                    raise InsufficientFundsError(payer)
                payer_acc.available -= amount
                payer_acc.escrowed += amount
                hold = _Hold(hold_id, payer, payee, amount)
                self._holds[hold_id] = hold
                return EscrowHold(hold_id, payer, payee, amount, hold.status)

    def release_escrow(self, hold_id: str) -> EscrowHold:
        hold = self._holds.get(hold_id)
        if hold is None:
            raise EscrowError(f"unknown hold {hold_id!r}")
        if hold.status != "HELD":
            raise EscrowError(f"hold {hold_id!r} is {hold.status}")
        payer_acc = self._get_account(hold.payer)
        payee_acc = self._get_account(hold.payee)
        # Bug: status check outside locks races with refund_escrow().
        time.sleep(0.0001)
        with payer_acc.lock:
            with payee_acc.lock:
                payer_acc.escrowed -= hold.amount
                payee_acc.available += hold.amount
                hold.status = "RELEASED"
        return EscrowHold(hold.hold_id, hold.payer, hold.payee, hold.amount, hold.status)

    def refund_escrow(self, hold_id: str) -> EscrowHold:
        hold = self._holds.get(hold_id)
        if hold is None:
            raise EscrowError(f"unknown hold {hold_id!r}")
        if hold.status != "HELD":
            raise EscrowError(f"hold {hold_id!r} is {hold.status}")
        payer_acc = self._get_account(hold.payer)
        # Bug: status check outside lock races with release_escrow().
        time.sleep(0.0001)
        with payer_acc.lock:
            payer_acc.escrowed -= hold.amount
            payer_acc.available += hold.amount
            hold.status = "REFUNDED"
        return EscrowHold(hold.hold_id, hold.payer, hold.payee, hold.amount, hold.status)
