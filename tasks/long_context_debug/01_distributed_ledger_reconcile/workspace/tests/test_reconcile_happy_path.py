"""Happy-path cross-shard reconciliation tests."""
from ledgerflow import (
    AccountType,
    ClearingCluster,
    TransferInstruction,
    verify_global_conservation,
)


def _make_cluster() -> ClearingCluster:
    c = ClearingCluster(["shard-us", "shard-eu", "shard-apac"])
    for shard, cust in [("shard-us", "cust:us1"), ("shard-eu", "cust:eu1"), ("shard-apac", "cust:ap1")]:
        c.register_account(shard, "equity:root", AccountType.EQUITY, "USD", allow_negative=True)
        c.register_account(shard, cust, AccountType.LIABILITY, "USD")
        c.seed_balance(shard, cust, "equity:root", "USD", 50_000, epoch=0)
    return c


def test_same_epoch_settled_transfers():
    c = _make_cluster()
    c.submit_transfer(
        TransferInstruction("tx-1", epoch=1, from_shard="shard-us", to_shard="shard-eu", source_account="cust:us1", dest_account="cust:eu1", currency="USD", amount_minor=1200)
    )
    c.submit_transfer(
        TransferInstruction("tx-2", epoch=1, from_shard="shard-eu", to_shard="shard-apac", source_account="cust:eu1", dest_account="cust:ap1", currency="USD", amount_minor=800)
    )
    report = c.reconcile(1, allow_in_flight=False)
    assert report.ok
    assert report.settled_transfers == ("tx-1", "tx-2")
    assert report.in_flight_transfers == ()
    assert report.net_transit_by_pair == {}
    assert verify_global_conservation(c.journals, epoch_cutoff=1, require_zero_transit=True) == []


def test_in_flight_outbound_allowed_and_strict():
    c = _make_cluster()
    c.submit_transfer(
        TransferInstruction(
            "tx-fly",
            epoch=1,
            from_shard="shard-us",
            to_shard="shard-eu",
            source_account="cust:us1",
            dest_account="cust:eu1",
            currency="USD",
            amount_minor=500,
            commit_inbound=False,
        )
    )
    r_lenient = c.reconcile(1, allow_in_flight=True)
    assert r_lenient.ok
    assert len(r_lenient.in_flight_transfers) == 1
    assert r_lenient.in_flight_transfers[0].transfer_id == "tx-fly"

    r_strict = c.reconcile(1, allow_in_flight=False)
    assert not r_strict.ok
    assert r_strict.discrepancies[0].kind == "UNSETTLED_OUTBOUND"


def test_unmatched_inbound_is_always_discrepancy():
    c = _make_cluster()
    c.submit_transfer(
        TransferInstruction(
            "tx-ghost",
            epoch=1,
            from_shard="shard-us",
            to_shard="shard-eu",
            source_account="cust:us1",
            dest_account="cust:eu1",
            currency="USD",
            amount_minor=700,
            commit_outbound=False,
        )
    )
    report = c.reconcile(1, allow_in_flight=True)
    assert not report.ok
    assert report.discrepancies[0].kind == "UNMATCHED_INBOUND"


def test_same_epoch_full_reversal():
    c = _make_cluster()
    c.submit_transfer(
        TransferInstruction("tx-rev", epoch=1, from_shard="shard-us", to_shard="shard-eu", source_account="cust:us1", dest_account="cust:eu1", currency="USD", amount_minor=1500)
    )
    c.submit_transfer(
        TransferInstruction("tx-rev", epoch=1, from_shard="shard-us", to_shard="shard-eu", source_account="cust:us1", dest_account="cust:eu1", currency="USD", amount_minor=1500, is_reversal=True)
    )
    report = c.reconcile(1, allow_in_flight=False)
    assert report.ok
    assert report.reversed_transfers == ("tx-rev",)
    assert c.journals["shard-us"].balance("cust:us1") == 50_000
    assert c.journals["shard-eu"].balance("cust:eu1") == 50_000
