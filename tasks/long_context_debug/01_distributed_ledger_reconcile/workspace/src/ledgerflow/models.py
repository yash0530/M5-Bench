"""Immutable domain models for LedgerFlow."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class AccountType(str, Enum):
    ASSET = "ASSET"
    LIABILITY = "LIABILITY"
    EQUITY = "EQUITY"
    REVENUE = "REVENUE"
    EXPENSE = "EXPENSE"
    TRANSIT = "TRANSIT"


class Side(str, Enum):
    DEBIT = "DEBIT"
    CREDIT = "CREDIT"

    def opposite(self) -> "Side":
        return Side.CREDIT if self is Side.DEBIT else Side.DEBIT


class LegRole(str, Enum):
    OUTBOUND = "OUTBOUND"
    INBOUND = "INBOUND"


@dataclass(frozen=True)
class CurrencySpec:
    code: str
    minor_unit_exponent: int
    settlement_cutoff_epochs: int
    clearing_transit_prefix: str


@dataclass(frozen=True)
class Account:
    account_id: str
    shard_id: str
    account_type: AccountType
    currency: str
    allow_negative: bool = False


@dataclass(frozen=True)
class Posting:
    account_id: str
    currency: str
    side: Side
    amount_minor: int
    memo: str = ""

    def __post_init__(self) -> None:
        if not self.account_id:
            raise ValueError("account_id must be non-empty")
        if not self.currency or len(self.currency) != 3 or not self.currency.isupper():
            raise ValueError(f"invalid ISO currency code: {self.currency!r}")
        if not isinstance(self.amount_minor, int) or isinstance(self.amount_minor, bool):
            raise TypeError("amount_minor must be an int")
        if self.amount_minor <= 0:
            raise ValueError("amount_minor must be strictly positive")


@dataclass(frozen=True)
class JournalEntry:
    entry_id: str
    shard_id: str
    epoch: int
    seq: int
    postings: tuple[Posting, ...]
    idempotency_key: str = ""
    transfer_id: str | None = None
    leg_role: LegRole | None = None
    from_shard: str | None = None
    to_shard: str | None = None
    is_reversal: bool = False
    metadata: tuple[tuple[str, str], ...] = ()

    @property
    def is_cross_shard(self) -> bool:
        return self.transfer_id is not None and self.leg_role is not None

    def currencies(self) -> tuple[str, ...]:
        return tuple(sorted({p.currency for p in self.postings}))

    def debit_total(self, currency: str) -> int:
        return sum(p.amount_minor for p in self.postings if p.currency == currency and p.side is Side.DEBIT)

    def credit_total(self, currency: str) -> int:
        return sum(p.amount_minor for p in self.postings if p.currency == currency and p.side is Side.CREDIT)


@dataclass(frozen=True)
class ShardCheckpoint:
    shard_id: str
    epoch: int
    cutoff_seq: int
    entry_count: int
    merkle_root: str
    account_balances: dict[tuple[str, str], int]
    gross_volume_by_currency: dict[str, int]
    transit_net_by_currency: dict[str, int]


@dataclass(frozen=True)
class TransferLegSummary:
    transfer_id: str
    currency: str
    amount_minor: int
    from_shard: str
    to_shard: str
    epoch: int
    is_reversal: bool


@dataclass(frozen=True)
class Discrepancy:
    kind: str
    transfer_id: str
    detail: str
    shard_id: str | None = None
    currency: str | None = None
    amount_minor: int | None = None


@dataclass(frozen=True)
class ReconciliationReport:
    target_epoch: int
    verified_shards: tuple[str, ...]
    settled_transfers: tuple[str, ...]
    reversed_transfers: tuple[str, ...]
    in_flight_transfers: tuple[TransferLegSummary, ...] = ()
    in_flight_reversals: tuple[TransferLegSummary, ...] = ()
    discrepancies: tuple[Discrepancy, ...] = ()
    net_transit_by_pair: dict[tuple[str, str, str], int] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return len(self.discrepancies) == 0
