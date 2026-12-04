"""Tests for epoch checkpoints under monotonic commit ordering."""
from dataclasses import replace

import pytest

from ledgerflow import (
    Account,
    AccountType,
    CheckpointDigestError,
    JournalEntry,
    Posting,
    ShardJournal,
    Side,
    build_checkpoint,
    verify_checkpoint,
)


def _journal_with_monotonic_epochs() -> ShardJournal:
    j = ShardJournal("shard-1")
    j.register_account(Account("equity:cap", "shard-1", AccountType.EQUITY, "USD", allow_negative=True))
    j.register_account(Account("customer:a", "shard-1", AccountType.LIABILITY, "USD"))
    j.register_account(Account("customer:b", "shard-1", AccountType.LIABILITY, "USD"))

    for idx, (epoch, amt, acct) in enumerate(
        [(1, 1000, "customer:a"), (1, 500, "customer:b"), (2, 250, "customer:a"), (3, 100, "customer:b")],
        start=1,
    ):
        j.append(
            JournalEntry(
                entry_id=f"e{idx}",
                shard_id="shard-1",
                epoch=epoch,
                seq=0,
                postings=(
                    Posting("equity:cap", "USD", Side.DEBIT, amt),
                    Posting(acct, "USD", Side.CREDIT, amt),
                ),
            )
        )
    return j


def test_monotonic_checkpoint_build_and_verify():
    j = _journal_with_monotonic_epochs()
    ck0 = build_checkpoint(j, 0)
    assert ck0.entry_count == 0
    assert ck0.cutoff_seq == 0
    verify_checkpoint(j, ck0)

    ck1 = build_checkpoint(j, 1)
    assert ck1.entry_count == 2
    assert ck1.cutoff_seq == 2
    assert ck1.account_balances[("customer:a", "USD")] == 1000
    assert ck1.account_balances[("customer:b", "USD")] == 500
    verify_checkpoint(j, ck1)

    ck2 = build_checkpoint(j, 2)
    assert ck2.entry_count == 3
    assert ck2.account_balances[("customer:a", "USD")] == 1250
    verify_checkpoint(j, ck2)


def test_tampered_checkpoint_fails_verification():
    j = _journal_with_monotonic_epochs()
    ck1 = build_checkpoint(j, 1)

    bad_root = replace(ck1, merkle_root="0" * 64)
    with pytest.raises(CheckpointDigestError):
        verify_checkpoint(j, bad_root)

    bad_count = replace(ck1, entry_count=99)
    with pytest.raises(CheckpointDigestError):
        verify_checkpoint(j, bad_count)

    bad_bal = replace(ck1, account_balances={**ck1.account_balances, ("customer:a", "USD"): 999999})
    with pytest.raises(CheckpointDigestError):
        verify_checkpoint(j, bad_bal)
