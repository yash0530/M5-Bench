"""Hidden ground-truth tests for LedgerFlow #208 (never shipped to agent)."""
from dataclasses import replace

import pytest

from ledgerflow import (
    Account,
    AccountType,
    CheckpointDigestError,
    ClearingCluster,
    JournalEntry,
    LegRole,
    Posting,
    ShardJournal,
    Side,
    TransferInstruction,
    build_checkpoint,
    canonical_entry_bytes,
    entry_digest,
    reconcile_epoch,
    verify_checkpoint,
)


def test_canonical_digest_distinguishes_reversal_and_sorts_by_currency_and_side():
    p_usd_d = Posting("acct:bridge", "USD", Side.DEBIT, 500)
    p_usd_c = Posting("acct:bridge", "USD", Side.CREDIT, 500)
    p_eur_d = Posting("acct:bridge", "EUR", Side.DEBIT, 500)
    p_eur_c = Posting("acct:bridge", "EUR", Side.CREDIT, 500)

    e1 = JournalEntry(
        entry_id="mc-1",
        shard_id="s1",
        epoch=1,
        seq=1,
        postings=(p_usd_d, p_usd_c, p_eur_d, p_eur_c),
        is_reversal=False,
    )
    e2 = JournalEntry(
        entry_id="mc-1",
        shard_id="s1",
        epoch=1,
        seq=1,
        postings=(p_eur_c, p_usd_c, p_eur_d, p_usd_d),
        is_reversal=False,
    )
    assert canonical_entry_bytes(e1) == canonical_entry_bytes(e2)
    assert entry_digest(e1) == entry_digest(e2)

    e_rev = replace(e1, is_reversal=True)
    assert entry_digest(e_rev) != entry_digest(e1)


def test_out_of_order_epoch_checkpoint_isolation():
    j = ShardJournal("shard-a")
    j.register_account(Account("eq:root", "shard-a", AccountType.EQUITY, "USD", allow_negative=True))
    j.register_account(Account("cust:1", "shard-a", AccountType.LIABILITY, "USD"))

    # seq=1 -> epoch 1 (+1000)
    j.append(
        JournalEntry(
            entry_id="e1",
            shard_id="shard-a",
            epoch=1,
            seq=0,
            postings=(
                Posting("eq:root", "USD", Side.DEBIT, 1000),
                Posting("cust:1", "USD", Side.CREDIT, 1000),
            ),
        )
    )
    # seq=2 -> epoch 2 arrives BEFORE late epoch 1 entry (+5000)
    j.append(
        JournalEntry(
            entry_id="e2-future",
            shard_id="shard-a",
            epoch=2,
            seq=0,
            postings=(
                Posting("eq:root", "USD", Side.DEBIT, 5000),
                Posting("cust:1", "USD", Side.CREDIT, 5000),
            ),
        )
    )
    # seq=3 -> late epoch 1 retry (+250)
    j.append(
        JournalEntry(
            entry_id="e1-late",
            shard_id="shard-a",
            epoch=1,
            seq=0,
            postings=(
                Posting("eq:root", "USD", Side.DEBIT, 250),
                Posting("cust:1", "USD", Side.CREDIT, 250),
            ),
        )
    )

    ck1 = build_checkpoint(j, 1)
    assert ck1.entry_count == 2
    assert ck1.cutoff_seq == 3
    assert ck1.account_balances[("cust:1", "USD")] == 1250
    assert ck1.gross_volume_by_currency == {"USD": 1250}
    verify_checkpoint(j, ck1)

    # A naive sequence-prefix checkpoint that included seq=2 MUST be rejected
    corrupt_ck1 = replace(
        ck1,
        entry_count=3,
        account_balances={**ck1.account_balances, ("cust:1", "USD"): 6250},
    )
    with pytest.raises(CheckpointDigestError):
        verify_checkpoint(j, corrupt_ck1)

    ck2 = build_checkpoint(j, 2)
    assert ck2.entry_count == 3
    assert ck2.account_balances[("cust:1", "USD")] == 6250
    verify_checkpoint(j, ck2)


def test_reconcile_epoch_does_not_cancel_against_future_epoch_reversal():
    c = ClearingCluster(["shard-us", "shard-eu"])
    c.register_account("shard-us", "eq:us", AccountType.EQUITY, "USD", allow_negative=True)
    c.register_account("shard-us", "cust:a", AccountType.LIABILITY, "USD")
    c.register_account("shard-eu", "eq:eu", AccountType.EQUITY, "USD", allow_negative=True)
    c.register_account("shard-eu", "cust:b", AccountType.LIABILITY, "USD")
    c.seed_balance("shard-us", "cust:a", "eq:us", "USD", 20_000, epoch=0)
    c.seed_balance("shard-eu", "cust:b", "eq:eu", "USD", 20_000, epoch=0)

    # Outbound in epoch 1, inbound missing in epoch 1, then outbound reversed in epoch 2
    c.submit_transfer(
        TransferInstruction("tx-skew", epoch=1, from_shard="shard-us", to_shard="shard-eu", source_account="cust:a", dest_account="cust:b", currency="USD", amount_minor=1500, commit_inbound=False)
    )
    c.submit_transfer(
        TransferInstruction("tx-skew", epoch=2, from_shard="shard-us", to_shard="shard-eu", source_account="cust:a", dest_account="cust:b", currency="USD", amount_minor=1500, commit_inbound=False, is_reversal=True)
    )

    rep1_lenient = c.reconcile(1, allow_in_flight=True)
    assert rep1_lenient.ok
    assert [x.transfer_id for x in rep1_lenient.in_flight_transfers] == ["tx-skew"]
    assert rep1_lenient.net_transit_by_pair == {("shard-us", "shard-eu", "USD"): 1500}

    rep1_strict = c.reconcile(1, allow_in_flight=False)
    assert not rep1_strict.ok
    assert rep1_strict.discrepancies[0].kind == "UNSETTLED_OUTBOUND"


def test_half_reversed_and_unmatched_inbound_reversal():
    c = ClearingCluster(["shard-us", "shard-eu"])
    c.register_account("shard-us", "eq:us", AccountType.EQUITY, "USD", allow_negative=True)
    c.register_account("shard-us", "cust:a", AccountType.LIABILITY, "USD")
    c.register_account("shard-eu", "eq:eu", AccountType.EQUITY, "USD", allow_negative=True)
    c.register_account("shard-eu", "cust:b", AccountType.LIABILITY, "USD")
    c.seed_balance("shard-us", "cust:a", "eq:us", "USD", 20_000, epoch=0)
    c.seed_balance("shard-eu", "cust:b", "eq:eu", "USD", 20_000, epoch=0)

    # tx-half: settled in epoch 1, outbound reversed in epoch 1, inbound NOT yet reversed
    c.submit_transfer(
        TransferInstruction("tx-half", epoch=1, from_shard="shard-us", to_shard="shard-eu", source_account="cust:a", dest_account="cust:b", currency="USD", amount_minor=900)
    )
    c.submit_transfer(
        TransferInstruction("tx-half", epoch=1, from_shard="shard-us", to_shard="shard-eu", source_account="cust:a", dest_account="cust:b", currency="USD", amount_minor=900, commit_inbound=False, is_reversal=True)
    )

    rep_lenient = c.reconcile(1, allow_in_flight=True)
    assert rep_lenient.ok
    assert "tx-half" not in rep_lenient.reversed_transfers
    assert [r.transfer_id for r in rep_lenient.in_flight_reversals] == ["tx-half"]
    assert rep_lenient.net_transit_by_pair == {("shard-us", "shard-eu", "USD"): -900}

    rep_strict = c.reconcile(1, allow_in_flight=False)
    assert not rep_strict.ok
    assert rep_strict.discrepancies[0].kind == "UNSETTLED_REVERSAL"

    # tx-bad-rev: inbound reversed without outbound reversal -> always discrepancy
    c.submit_transfer(
        TransferInstruction("tx-bad-rev", epoch=2, from_shard="shard-us", to_shard="shard-eu", source_account="cust:a", dest_account="cust:b", currency="USD", amount_minor=400)
    )
    c.submit_transfer(
        TransferInstruction("tx-bad-rev", epoch=2, from_shard="shard-us", to_shard="shard-eu", source_account="cust:a", dest_account="cust:b", currency="USD", amount_minor=400, commit_outbound=False, is_reversal=True)
    )
    rep2 = c.reconcile(2, allow_in_flight=True)
    assert not rep2.ok
    kinds = {d.transfer_id: d.kind for d in rep2.discrepancies}
    assert kinds["tx-bad-rev"] == "UNMATCHED_INBOUND_REVERSAL"


def test_orphan_reversal_and_leg_amount_mismatch():
    c = ClearingCluster(["shard-us", "shard-eu"])
    c.register_account("shard-us", "eq:us", AccountType.EQUITY, "USD", allow_negative=True)
    c.register_account("shard-us", "cust:a", AccountType.LIABILITY, "USD")
    c.register_account("shard-eu", "eq:eu", AccountType.EQUITY, "USD", allow_negative=True)
    c.register_account("shard-eu", "cust:b", AccountType.LIABILITY, "USD")
    c.seed_balance("shard-us", "cust:a", "eq:us", "USD", 20_000, epoch=0)
    c.seed_balance("shard-eu", "cust:b", "eq:eu", "USD", 20_000, epoch=0)

    # Orphan reversal with no prior original
    c.submit_transfer(
        TransferInstruction("tx-orphan", epoch=1, from_shard="shard-us", to_shard="shard-eu", source_account="cust:a", dest_account="cust:b", currency="USD", amount_minor=300, is_reversal=True)
    )
    # Outbound/Inbound amount mismatch on tx-mismatch
    c.submit_transfer(
        TransferInstruction("tx-mismatch", epoch=1, from_shard="shard-us", to_shard="shard-eu", source_account="cust:a", dest_account="cust:b", currency="USD", amount_minor=1000, commit_inbound=False)
    )
    c.submit_transfer(
        TransferInstruction("tx-mismatch", epoch=1, from_shard="shard-us", to_shard="shard-eu", source_account="cust:a", dest_account="cust:b", currency="USD", amount_minor=999, commit_outbound=False)
    )

    rep = c.reconcile(1, allow_in_flight=True)
    assert not rep.ok
    by_id = {d.transfer_id: d.kind for d in rep.discrepancies}
    assert by_id["tx-orphan"] == "ORPHAN_REVERSAL"
    assert by_id["tx-mismatch"] == "LEG_MISMATCH"
