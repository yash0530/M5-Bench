"""Tests for clearing batch ingestion and FX swap execution."""
import json
from decimal import Decimal

from ledgerflow import (
    Account,
    AccountType,
    FXQuote,
    ShardJournal,
    Side,
    Posting,
    JournalEntry,
    build_checkpoint,
    reconcile_epoch,
)
from ledgerflow.batch import apply_clearing_batch, execute_fx_swap, parse_batch_json


def test_batch_ingestion_with_fee_split():
    us = ShardJournal("shard-us")
    eu = ShardJournal("shard-eu")
    us.register_account(Account("equity:cap", "shard-us", AccountType.EQUITY, "USD", allow_negative=True))
    us.register_account(Account("cust:alice", "shard-us", AccountType.LIABILITY, "USD"))
    us.register_account(Account("fee:platform", "shard-us", AccountType.REVENUE, "USD"))
    us.register_account(Account("fee:network", "shard-us", AccountType.REVENUE, "USD"))
    eu.register_account(Account("cust:bob", "shard-eu", AccountType.LIABILITY, "USD"))

    us.append(
        JournalEntry(
            entry_id="seed",
            shard_id="shard-us",
            epoch=0,
            seq=0,
            postings=(
                Posting("equity:cap", "USD", Side.DEBIT, 10_000),
                Posting("cust:alice", "USD", Side.CREDIT, 10_000),
            ),
        )
    )

    payload = json.dumps(
        {
            "batch_id": "b-001",
            "transfers": [
                {
                    "transfer_id": "tx-10",
                    "epoch": 1,
                    "from_shard": "shard-us",
                    "to_shard": "shard-eu",
                    "source_account": "cust:alice",
                    "dest_account": "cust:bob",
                    "currency": "USD",
                    "amount_minor": 2000,
                    "fee_minor": 100,
                    "fee_recipients": [
                        {"account_id": "fee:platform", "weight": 3},
                        {"account_id": "fee:network", "weight": 1},
                    ],
                }
            ],
        }
    )
    batch_id, reqs = parse_batch_json(payload)
    journals = {"shard-us": us, "shard-eu": eu}
    summary = apply_clearing_batch(batch_id, reqs, journals)
    assert summary.total_principal_by_currency == {"USD": 2000}
    assert summary.total_fees_by_currency == {"USD": 100}
    assert us.balance("cust:alice") == 7900
    assert us.balance("fee:platform") == 75
    assert us.balance("fee:network") == 25
    assert eu.balance("cust:bob") == 2000

    ckpts = {sid: build_checkpoint(j, 1) for sid, j in journals.items()}
    rep = reconcile_epoch(journals, ckpts, 1, allow_in_flight=False)
    assert rep.ok
    assert rep.settled_transfers == ("tx-10",)


def test_fx_swap_multi_currency_balances():
    j = ShardJournal("shard-fx")
    j.register_account(Account("eq:usd", "shard-fx", AccountType.EQUITY, "USD", allow_negative=True))
    j.register_account(Account("eq:jpy", "shard-fx", AccountType.EQUITY, "JPY", allow_negative=True))
    j.register_account(Account("cust:usd", "shard-fx", AccountType.LIABILITY, "USD"))
    j.register_account(Account("cust:jpy", "shard-fx", AccountType.LIABILITY, "JPY"))
    j.register_account(Account("desk:usd", "shard-fx", AccountType.ASSET, "USD", allow_negative=True))
    j.register_account(Account("desk:jpy", "shard-fx", AccountType.ASSET, "JPY", allow_negative=True))

    j.append(
        JournalEntry(
            entry_id="seed-u",
            shard_id="shard-fx",
            epoch=0,
            seq=0,
            postings=(
                Posting("eq:usd", "USD", Side.DEBIT, 50_000),
                Posting("cust:usd", "USD", Side.CREDIT, 50_000),
            ),
        )
    )
    j.append(
        JournalEntry(
            entry_id="seed-j",
            shard_id="shard-fx",
            epoch=0,
            seq=0,
            postings=(
                Posting("eq:jpy", "JPY", Side.DEBIT, 100_000),
                Posting("desk:jpy", "JPY", Side.CREDIT, 100_000),
            ),
        )
    )

    execute_fx_swap(
        swap_id="sw-1",
        shard_id="shard-fx",
        epoch=1,
        journal=j,
        customer_base_acct="cust:usd",
        customer_quote_acct="cust:jpy",
        house_base_acct="desk:usd",
        house_quote_acct="desk:jpy",
        base_amount_minor=10_000,
        quote=FXQuote("USD", "JPY", Decimal("150.00"), spread_bps=0),
    )
    assert j.balance("cust:usd") == 40_000
    assert j.balance("cust:jpy") == 15_000
