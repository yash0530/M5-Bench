"""Tests for canonical codec, FX conversion, and Hamilton allocation."""
from decimal import Decimal

import pytest

from ledgerflow import (
    CurrencyRegistry,
    FXQuote,
    JournalEntry,
    Posting,
    Side,
    UnknownCurrencyError,
    allocate_hamilton,
    canonical_entry_bytes,
    compute_merkle_root,
    convert_minor,
    entry_digest,
    split_fee_postings,
)


def test_currency_registry_precision():
    reg = CurrencyRegistry.from_json()
    assert reg.to_minor("12.34", "USD") == 1234
    assert reg.to_minor("1500", "JPY") == 1500
    assert reg.to_minor("1.234", "BHD") == 1234
    assert reg.from_minor(1234, "BHD") == Decimal("1.234")
    with pytest.raises(UnknownCurrencyError):
        reg.get("XYZ")


def test_hamilton_allocation_conserves_exact_minor_units():
    shares = allocate_hamilton(100, [1, 1, 1])
    assert shares == [34, 33, 33]
    assert sum(shares) == 100

    weighted = allocate_hamilton(1000, [3, 5, 2])
    assert weighted == [300, 500, 200]

    skewed = allocate_hamilton(17, [10, 20, 30, 40])
    assert sum(skewed) == 17
    assert skewed == [2, 3, 5, 7]


def test_fx_conversion_with_spread():
    reg = CurrencyRegistry.from_json()
    quote = FXQuote(base_currency="USD", quote_currency="JPY", rate=Decimal("150.00"), spread_bps=25)
    # 100.00 USD * 150 * 0.9975 = 14962.5 -> 14962 JPY (round half even)
    assert convert_minor(10_000, quote, reg) == 14962


def test_split_fee_postings_balanced():
    postings = split_fee_postings(
        payer_account="customer:alice",
        currency="USD",
        total_fee_minor=101,
        recipients=[("fee:platform", 7), ("fee:partner", 3)],
    )
    debits = sum(p.amount_minor for p in postings if p.side is Side.DEBIT)
    credits = sum(p.amount_minor for p in postings if p.side is Side.CREDIT)
    assert debits == credits == 101


def test_canonical_digest_invariant_to_distinct_posting_order():
    p1 = Posting("cash:vault", "USD", Side.DEBIT, 500)
    p2 = Posting("customer:bob", "USD", Side.CREDIT, 500)
    e1 = JournalEntry(entry_id="e1", shard_id="s1", epoch=1, seq=1, postings=(p1, p2))
    e2 = JournalEntry(entry_id="e1", shard_id="s1", epoch=1, seq=1, postings=(p2, p1))
    assert canonical_entry_bytes(e1) == canonical_entry_bytes(e2)
    assert entry_digest(e1) == entry_digest(e2)


def test_merkle_root_deterministic():
    e1 = JournalEntry(
        entry_id="e1",
        shard_id="s1",
        epoch=1,
        seq=1,
        postings=(
            Posting("cash:vault", "USD", Side.DEBIT, 200),
            Posting("customer:a", "USD", Side.CREDIT, 200),
        ),
    )
    e2 = JournalEntry(
        entry_id="e2",
        shard_id="s1",
        epoch=1,
        seq=2,
        postings=(
            Posting("cash:vault", "USD", Side.DEBIT, 300),
            Posting("customer:b", "USD", Side.CREDIT, 300),
        ),
    )
    assert compute_merkle_root([e1, e2]) == compute_merkle_root([e2, e1])
    assert compute_merkle_root([]) != compute_merkle_root([e1])
