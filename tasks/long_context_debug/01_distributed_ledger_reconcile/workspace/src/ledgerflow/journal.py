"""Append-only per-shard double-entry journal."""
from __future__ import annotations

from dataclasses import replace

from .clearing import CurrencyRegistry
from .codec import payload_fingerprint
from .errors import (
    IdempotencyConflictError,
    InvalidPostingError,
    UnbalancedEntryError,
    UnknownAccountError,
)
from .models import Account, AccountType, JournalEntry, Posting, Side


def signed_delta(account_type: AccountType, side: Side, amount_minor: int) -> int:
    """Signed balance delta in normal-balance convention.

    ASSET and EXPENSE accounts increase on DEBIT.
    LIABILITY, EQUITY, REVENUE, and TRANSIT accounts increase on CREDIT.
    """
    debit_normal = account_type in (AccountType.ASSET, AccountType.EXPENSE)
    if debit_normal:
        return amount_minor if side is Side.DEBIT else -amount_minor
    return amount_minor if side is Side.CREDIT else -amount_minor


class ShardJournal:
    """In-memory append-only journal for a single settlement shard."""

    def __init__(self, shard_id: str, registry: CurrencyRegistry | None = None) -> None:
        self.shard_id = shard_id
        self.registry = registry or CurrencyRegistry.from_json()
        self._accounts: dict[str, Account] = {}
        self._entries: list[JournalEntry] = []
        self._by_idempotency: dict[str, tuple[str, JournalEntry]] = {}
        self._balances: dict[tuple[str, str], int] = {}

    def register_account(self, account: Account) -> None:
        if account.shard_id != self.shard_id:
            raise UnknownAccountError(f"account {account.account_id} belongs to {account.shard_id}, not {self.shard_id}")
        self.registry.get(account.currency)
        if account.account_id in self._accounts:
            existing = self._accounts[account.account_id]
            if existing != account:
                raise InvalidPostingError(f"conflicting re-registration of account {account.account_id}")
            return
        self._accounts[account.account_id] = account
        self._balances.setdefault((account.account_id, account.currency), 0)

    def ensure_transit_account(self, account_id: str, currency: str) -> Account:
        if account_id in self._accounts:
            return self._accounts[account_id]
        acct = Account(
            account_id=account_id,
            shard_id=self.shard_id,
            account_type=AccountType.TRANSIT,
            currency=currency,
            allow_negative=True,
        )
        self.register_account(acct)
        return acct

    def account(self, account_id: str) -> Account:
        if account_id not in self._accounts:
            raise UnknownAccountError(f"unknown account {account_id!r} on shard {self.shard_id}")
        return self._accounts[account_id]

    def accounts(self) -> dict[str, Account]:
        return dict(self._accounts)

    def entries(self) -> tuple[JournalEntry, ...]:
        return tuple(self._entries)

    def head_seq(self) -> int:
        return len(self._entries)

    def balance(self, account_id: str, currency: str | None = None) -> int:
        acct = self.account(account_id)
        ccy = currency or acct.currency
        return self._balances.get((account_id, ccy), 0)

    def _validate_entry(self, entry: JournalEntry) -> None:
        if entry.shard_id != self.shard_id:
            raise InvalidPostingError(f"entry shard {entry.shard_id} != journal shard {self.shard_id}")
        if entry.epoch < 0:
            raise InvalidPostingError(f"epoch must be non-negative, got {entry.epoch}")
        if len(entry.postings) < 2:
            raise InvalidPostingError("JournalEntry must contain at least 2 postings")

        by_ccy: dict[str, dict[Side, int]] = {}
        for p in entry.postings:
            self.registry.get(p.currency)
            acct = self.account(p.account_id)
            if acct.currency != p.currency:
                raise InvalidPostingError(
                    f"posting currency {p.currency} does not match account {acct.account_id} ({acct.currency})"
                )
            bucket = by_ccy.setdefault(p.currency, {Side.DEBIT: 0, Side.CREDIT: 0})
            bucket[p.side] += p.amount_minor

        for ccy, totals in by_ccy.items():
            if totals[Side.DEBIT] != totals[Side.CREDIT]:
                raise UnbalancedEntryError(
                    f"entry {entry.entry_id} unbalanced for {ccy}: debit={totals[Side.DEBIT]} credit={totals[Side.CREDIT]}"
                )

        if entry.is_cross_shard:
            if not entry.from_shard or not entry.to_shard or entry.from_shard == entry.to_shard:
                raise InvalidPostingError("cross-shard entry requires distinct from_shard and to_shard")

    def append(self, entry: JournalEntry) -> JournalEntry:
        """Validate and append ``entry``, assigning a monotonic commit ``seq``."""
        self._validate_entry(entry)

        if entry.idempotency_key:
            fp = payload_fingerprint(entry)
            if entry.idempotency_key in self._by_idempotency:
                prev_fp, prev_entry = self._by_idempotency[entry.idempotency_key]
                if prev_fp != fp:
                    raise IdempotencyConflictError(
                        f"idempotency key {entry.idempotency_key!r} reused with mismatched payload"
                    )
                return prev_entry

        next_seq = len(self._entries) + 1
        committed = replace(entry, seq=next_seq)

        # Check non-negative constraints on projected balances before mutating state
        projected: dict[tuple[str, str], int] = {}
        for p in committed.postings:
            acct = self._accounts[p.account_id]
            key = (p.account_id, p.currency)
            cur = projected.get(key, self._balances.get(key, 0))
            cur += signed_delta(acct.account_type, p.side, p.amount_minor)
            projected[key] = cur

        for (acct_id, _), bal in projected.items():
            acct = self._accounts[acct_id]
            if not acct.allow_negative and bal < 0:
                raise InvalidPostingError(f"account {acct_id} cannot go negative ({bal})")

        self._balances.update(projected)
        self._entries.append(committed)
        if committed.idempotency_key:
            self._by_idempotency[committed.idempotency_key] = (payload_fingerprint(committed), committed)
        return committed
