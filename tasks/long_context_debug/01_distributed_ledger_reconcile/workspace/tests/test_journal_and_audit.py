"""Tests for ShardJournal invariants, idempotency, and global audit."""
import pytest

from ledgerflow import (
    Account,
    AccountType,
    IdempotencyConflictError,
    InvalidPostingError,
    JournalEntry,
    Posting,
    ShardJournal,
    Side,
    UnbalancedEntryError,
    compute_trial_balance,
    verify_global_conservation,
)


def _setup_journal() -> ShardJournal:
    j = ShardJournal("shard-a")
    j.register_account(Account("equity:init", "shard-a", AccountType.EQUITY, "USD", allow_negative=True))
    j.register_account(Account("cash:main", "shard-a", AccountType.ASSET, "USD"))
    j.register_account(Account("customer:alice", "shard-a", AccountType.LIABILITY, "USD"))
    j.register_account(Account("customer:bob", "shard-a", AccountType.LIABILITY, "USD"))
    j.register_account(Account("customer:bob_eur", "shard-a", AccountType.LIABILITY, "EUR", allow_negative=True))
    j.register_account(Account("fx:eur_pos", "shard-a", AccountType.ASSET, "EUR", allow_negative=True))
    return j


def test_double_entry_and_balances():
    j = _setup_journal()
    j.append(
        JournalEntry(
            entry_id="seed-1",
            shard_id="shard-a",
            epoch=1,
            seq=0,
            idempotency_key="k1",
            postings=(
                Posting("equity:init", "USD", Side.DEBIT, 10000),
                Posting("customer:alice", "USD", Side.CREDIT, 10000),
            ),
        )
    )
    j.append(
        JournalEntry(
            entry_id="xfer-1",
            shard_id="shard-a",
            epoch=1,
            seq=0,
            idempotency_key="k2",
            postings=(
                Posting("customer:alice", "USD", Side.DEBIT, 2500),
                Posting("customer:bob", "USD", Side.CREDIT, 2500),
            ),
        )
    )
    assert j.balance("customer:alice") == 7500
    assert j.balance("customer:bob") == 2500
    assert j.balance("equity:init") == -10000


def test_unbalanced_and_overdraft_rejected():
    j = _setup_journal()
    with pytest.raises(UnbalancedEntryError):
        j.append(
            JournalEntry(
                entry_id="bad-1",
                shard_id="shard-a",
                epoch=1,
                seq=0,
                postings=(
                    Posting("equity:init", "USD", Side.DEBIT, 100),
                    Posting("customer:alice", "USD", Side.CREDIT, 99),
                ),
            )
        )

    with pytest.raises(InvalidPostingError):
        j.append(
            JournalEntry(
                entry_id="overdraft",
                shard_id="shard-a",
                epoch=1,
                seq=0,
                postings=(
                    Posting("customer:alice", "USD", Side.DEBIT, 50),
                    Posting("customer:bob", "USD", Side.CREDIT, 50),
                ),
            )
        )


def test_idempotency_replay_and_conflict():
    j = _setup_journal()
    e = JournalEntry(
        entry_id="seed-1",
        shard_id="shard-a",
        epoch=1,
        seq=0,
        idempotency_key="same-key",
        postings=(
            Posting("equity:init", "USD", Side.DEBIT, 500),
            Posting("customer:alice", "USD", Side.CREDIT, 500),
        ),
    )
    c1 = j.append(e)
    c2 = j.append(e)
    assert c1.seq == c2.seq == 1
    assert j.head_seq() == 1

    conflicting = JournalEntry(
        entry_id="seed-2",
        shard_id="shard-a",
        epoch=1,
        seq=0,
        idempotency_key="same-key",
        postings=(
            Posting("equity:init", "USD", Side.DEBIT, 600),
            Posting("customer:alice", "USD", Side.CREDIT, 600),
        ),
    )
    with pytest.raises(IdempotencyConflictError):
        j.append(conflicting)


def test_multi_currency_conservation_and_trial_balance():
    j = _setup_journal()
    j.append(
        JournalEntry(
            entry_id="fx-1",
            shard_id="shard-a",
            epoch=1,
            seq=0,
            postings=(
                Posting("equity:init", "USD", Side.DEBIT, 1000),
                Posting("customer:alice", "USD", Side.CREDIT, 1000),
                Posting("fx:eur_pos", "EUR", Side.DEBIT, 920),
                Posting("customer:bob_eur", "EUR", Side.CREDIT, 920),
            ),
        )
    )
    tb = compute_trial_balance({"shard-a": j})
    assert tb.is_balanced
    assert tb.debits_by_currency == {"EUR": 920, "USD": 1000}
    assert verify_global_conservation({"shard-a": j}, require_zero_transit=True) == []
