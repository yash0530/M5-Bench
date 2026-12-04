#!/usr/bin/env bash
# Oracle fix for LedgerFlow #208:
# 1. codec.py: full total-order sort key on postings + include is_reversal in canonical_entry_dict
# 2. checkpoint.py: select entries strictly by e.epoch <= target_epoch (not seq <= cutoff_seq)
# 3. reconcile.py: scope leg pairing to e.epoch <= target_epoch and pair original vs reversal legs separately
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

"$PY" - <<'PYEOF'
from pathlib import Path


def sub(path: str, old: str, new: str) -> None:
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    assert text.count(old) == 1, (path, old)
    p.write_text(text.replace(old, new), encoding="utf-8")


# 1. Fix codec.py
sub(
    "src/ledgerflow/codec.py",
    '''def sort_postings(postings: Iterable[Posting]) -> list[Posting]:
    """Order postings canonically so equivalent entries yield identical digests."""
    # NOTE: Canonical posting ordering per PROTOCOL_SPEC.md Section 2.
    return sorted(
        postings,
        key=lambda p: (p.account_id, p.amount_minor),
    )''',
    '''def sort_postings(postings: Iterable[Posting]) -> list[Posting]:
    """Order postings canonically so equivalent entries yield identical digests."""
    return sorted(
        postings,
        key=lambda p: (p.account_id, p.currency, p.side.value, p.amount_minor, p.memo),
    )''',
)

sub(
    "src/ledgerflow/codec.py",
    '''        "from_shard": entry.from_shard,
        "to_shard": entry.to_shard,
        "postings": [canonical_posting_dict(p) for p in sort_postings(entry.postings)],''',
    '''        "from_shard": entry.from_shard,
        "to_shard": entry.to_shard,
        "is_reversal": entry.is_reversal,
        "postings": [canonical_posting_dict(p) for p in sort_postings(entry.postings)],''',
)

# 2. Fix checkpoint.py
sub(
    "src/ledgerflow/checkpoint.py",
    '''def _select_checkpoint_entries(journal: ShardJournal, target_epoch: int) -> list:
    all_entries = journal.entries()
    eligible = [e for e in all_entries if e.epoch <= target_epoch]
    if not eligible:
        return []
    cutoff_seq = max(e.seq for e in eligible)
    # BUG: Assumes commit seq is monotonic with epoch; interleaved future-epoch
    # entries with seq <= cutoff_seq leak into the target_epoch checkpoint.
    return [e for e in all_entries if e.seq <= cutoff_seq]''',
    '''def _select_checkpoint_entries(journal: ShardJournal, target_epoch: int) -> list:
    return sorted((e for e in journal.entries() if e.epoch <= target_epoch), key=lambda e: e.seq)''',
)

# 3. Fix reconcile.py
Path("src/ledgerflow/reconcile.py").write_text(
    '''"""Cross-shard transfer leg pairing and epoch reconciliation."""
from __future__ import annotations

from dataclasses import dataclass

from .checkpoint import verify_checkpoint
from .errors import MissingCheckpointError
from .journal import ShardJournal
from .models import (
    AccountType,
    Discrepancy,
    JournalEntry,
    LegRole,
    ReconciliationReport,
    ShardCheckpoint,
    Side,
    TransferLegSummary,
)


@dataclass(frozen=True)
class _ParsedLeg:
    entry: JournalEntry
    currency: str
    amount_minor: int
    from_shard: str
    to_shard: str

    def signature(self) -> tuple[str, int, str, str]:
        return (self.currency, self.amount_minor, self.from_shard, self.to_shard)


def _extract_leg(entry: JournalEntry, journal: ShardJournal) -> _ParsedLeg | None:
    if not entry.is_cross_shard:
        return None
    accounts = journal.accounts()
    transit_postings = [
        p for p in entry.postings if accounts[p.account_id].account_type is AccountType.TRANSIT
    ]
    if not transit_postings:
        return None
    tp = transit_postings[0]
    return _ParsedLeg(
        entry=entry,
        currency=tp.currency,
        amount_minor=tp.amount_minor,
        from_shard=entry.from_shard or "",
        to_shard=entry.to_shard or "",
    )


def _summary(transfer_id: str, leg: _ParsedLeg) -> TransferLegSummary:
    return TransferLegSummary(
        transfer_id=transfer_id,
        currency=leg.currency,
        amount_minor=leg.amount_minor,
        from_shard=leg.from_shard,
        to_shard=leg.to_shard,
        epoch=leg.entry.epoch,
        is_reversal=leg.entry.is_reversal,
    )


def reconcile_epoch(
    journals: dict[str, ShardJournal],
    checkpoints: dict[str, ShardCheckpoint],
    target_epoch: int,
    *,
    allow_in_flight: bool = True,
) -> ReconciliationReport:
    """Reconcile cross-shard legs and verify shard checkpoints at ``target_epoch``."""
    verified: list[str] = []
    for shard_id in sorted(journals):
        if shard_id not in checkpoints:
            raise MissingCheckpointError(f"missing checkpoint for shard {shard_id} at epoch {target_epoch}")
        ckpt = checkpoints[shard_id]
        if ckpt.epoch != target_epoch:
            raise MissingCheckpointError(
                f"checkpoint for shard {shard_id} has epoch {ckpt.epoch}, expected {target_epoch}"
            )
        verify_checkpoint(journals[shard_id], ckpt)
        verified.append(shard_id)

    by_transfer: dict[str, list[_ParsedLeg]] = {}
    net_transit_by_pair: dict[tuple[str, str, str], int] = {}

    for shard_id in sorted(journals):
        j = journals[shard_id]
        accounts = j.accounts()
        for entry in j.entries():
            if entry.epoch > target_epoch:
                continue
            parsed = _extract_leg(entry, j)
            if parsed is None:
                continue
            assert entry.transfer_id is not None
            by_transfer.setdefault(entry.transfer_id, []).append(parsed)
            pair_key = (parsed.from_shard, parsed.to_shard, parsed.currency)
            signed = 0
            for p in entry.postings:
                if accounts[p.account_id].account_type is AccountType.TRANSIT:
                    signed += p.amount_minor if p.side is Side.CREDIT else -p.amount_minor
            net_transit_by_pair[pair_key] = net_transit_by_pair.get(pair_key, 0) + signed

    settled: list[str] = []
    reversed_ids: list[str] = []
    in_flight_transfers: list[TransferLegSummary] = []
    in_flight_reversals: list[TransferLegSummary] = []
    discrepancies: list[Discrepancy] = []

    for transfer_id in sorted(by_transfer):
        legs = by_transfer[transfer_id]
        orig_out = [l for l in legs if not l.entry.is_reversal and l.entry.leg_role is LegRole.OUTBOUND]
        orig_in = [l for l in legs if not l.entry.is_reversal and l.entry.leg_role is LegRole.INBOUND]
        rev_out = [l for l in legs if l.entry.is_reversal and l.entry.leg_role is LegRole.OUTBOUND]
        rev_in = [l for l in legs if l.entry.is_reversal and l.entry.leg_role is LegRole.INBOUND]

        tx_bad = False
        for bucket_name, bucket in (
            ("outbound", orig_out),
            ("inbound", orig_in),
            ("outbound_reversal", rev_out),
            ("inbound_reversal", rev_in),
        ):
            if len(bucket) > 1:
                tx_bad = True
                discrepancies.append(
                    Discrepancy(
                        kind="DUPLICATE_LEG",
                        transfer_id=transfer_id,
                        detail=f"duplicate {bucket_name} legs ({len(bucket)})",
                    )
                )

        if tx_bad:
            continue

        if orig_out and orig_in:
            if orig_out[0].signature() != orig_in[0].signature():
                tx_bad = True
                discrepancies.append(
                    Discrepancy(
                        kind="LEG_MISMATCH",
                        transfer_id=transfer_id,
                        detail=f"outbound {orig_out[0].signature()} != inbound {orig_in[0].signature()}",
                    )
                )
        elif orig_out and not orig_in:
            in_flight_transfers.append(_summary(transfer_id, orig_out[0]))
            if not allow_in_flight:
                tx_bad = True
                discrepancies.append(
                    Discrepancy(
                        kind="UNSETTLED_OUTBOUND",
                        transfer_id=transfer_id,
                        detail=f"outbound leg in epoch {orig_out[0].entry.epoch} has no matching inbound leg",
                        shard_id=orig_out[0].from_shard,
                        currency=orig_out[0].currency,
                        amount_minor=orig_out[0].amount_minor,
                    )
                )
        elif orig_in and not orig_out:
            tx_bad = True
            discrepancies.append(
                Discrepancy(
                    kind="UNMATCHED_INBOUND",
                    transfer_id=transfer_id,
                    detail="inbound leg present without matching outbound leg",
                    shard_id=orig_in[0].to_shard,
                    currency=orig_in[0].currency,
                    amount_minor=orig_in[0].amount_minor,
                )
            )

        if rev_out and not orig_out:
            tx_bad = True
            discrepancies.append(
                Discrepancy(
                    kind="ORPHAN_REVERSAL",
                    transfer_id=transfer_id,
                    detail="outbound reversal without original outbound leg",
                    shard_id=rev_out[0].from_shard,
                    currency=rev_out[0].currency,
                    amount_minor=rev_out[0].amount_minor,
                )
            )
        elif rev_out and orig_out and rev_out[0].signature() != orig_out[0].signature():
            tx_bad = True
            discrepancies.append(
                Discrepancy(
                    kind="LEG_MISMATCH",
                    transfer_id=transfer_id,
                    detail="outbound reversal does not match original outbound leg",
                )
            )

        if rev_in and not orig_in:
            tx_bad = True
            discrepancies.append(
                Discrepancy(
                    kind="ORPHAN_REVERSAL",
                    transfer_id=transfer_id,
                    detail="inbound reversal without original inbound leg",
                    shard_id=rev_in[0].to_shard,
                    currency=rev_in[0].currency,
                    amount_minor=rev_in[0].amount_minor,
                )
            )
        elif rev_in and orig_in and rev_in[0].signature() != orig_in[0].signature():
            tx_bad = True
            discrepancies.append(
                Discrepancy(
                    kind="LEG_MISMATCH",
                    transfer_id=transfer_id,
                    detail="inbound reversal does not match original inbound leg",
                )
            )

        if not tx_bad:
            if rev_out and rev_in:
                reversed_ids.append(transfer_id)
            elif rev_out and not rev_in:
                in_flight_reversals.append(_summary(transfer_id, rev_out[0]))
                if not allow_in_flight:
                    discrepancies.append(
                        Discrepancy(
                            kind="UNSETTLED_REVERSAL",
                            transfer_id=transfer_id,
                            detail=f"outbound reversal in epoch {rev_out[0].entry.epoch} has no matching inbound reversal",
                            shard_id=rev_out[0].from_shard,
                            currency=rev_out[0].currency,
                            amount_minor=rev_out[0].amount_minor,
                        )
                    )
            elif rev_in and not rev_out:
                discrepancies.append(
                    Discrepancy(
                        kind="UNMATCHED_INBOUND_REVERSAL",
                        transfer_id=transfer_id,
                        detail="inbound reversal present without matching outbound reversal",
                        shard_id=rev_in[0].to_shard,
                        currency=rev_in[0].currency,
                        amount_minor=rev_in[0].amount_minor,
                    )
                )
            elif orig_out and orig_in:
                settled.append(transfer_id)

    cleaned_pairs = {k: v for k, v in net_transit_by_pair.items() if v != 0}
    return ReconciliationReport(
        target_epoch=target_epoch,
        verified_shards=tuple(verified),
        settled_transfers=tuple(settled),
        reversed_transfers=tuple(reversed_ids),
        in_flight_transfers=tuple(in_flight_transfers),
        in_flight_reversals=tuple(in_flight_reversals),
        discrepancies=tuple(discrepancies),
        net_transit_by_pair=cleaned_pairs,
    )
''',
    encoding="utf-8",
)
PYEOF

cat > tests/test_epoch_reconcile_regression.py <<'PYEOF'
"""Regression tests for LedgerFlow #208 (out-of-order epochs, codec, reversals)."""
from dataclasses import replace

from ledgerflow import (
    Account,
    AccountType,
    ClearingCluster,
    JournalEntry,
    Posting,
    ShardJournal,
    Side,
    TransferInstruction,
    build_checkpoint,
    canonical_entry_bytes,
    entry_digest,
    verify_checkpoint,
)


def test_canonical_digest_with_equal_amount_multi_currency_postings_and_reversal():
    p1 = Posting("bridge:main", "USD", Side.DEBIT, 1000)
    p2 = Posting("bridge:main", "USD", Side.CREDIT, 1000)
    p3 = Posting("bridge:main", "EUR", Side.DEBIT, 1000)
    p4 = Posting("bridge:main", "EUR", Side.CREDIT, 1000)
    e1 = JournalEntry("e-mc", "s1", 1, 1, (p1, p2, p3, p4), is_reversal=False)
    e2 = JournalEntry("e-mc", "s1", 1, 1, (p4, p2, p3, p1), is_reversal=False)
    assert canonical_entry_bytes(e1) == canonical_entry_bytes(e2)
    assert entry_digest(e1) == entry_digest(e2)
    assert entry_digest(replace(e1, is_reversal=True)) != entry_digest(e1)


def test_checkpoint_isolates_out_of_order_future_epoch_entries():
    j = ShardJournal("shard-us")
    j.register_account(Account("eq:root", "shard-us", AccountType.EQUITY, "USD", allow_negative=True))
    j.register_account(Account("cust:a", "shard-us", AccountType.LIABILITY, "USD"))

    j.append(JournalEntry("e1", "shard-us", 1, 0, (Posting("eq:root", "USD", Side.DEBIT, 400), Posting("cust:a", "USD", Side.CREDIT, 400))))
    j.append(JournalEntry("e2", "shard-us", 2, 0, (Posting("eq:root", "USD", Side.DEBIT, 900), Posting("cust:a", "USD", Side.CREDIT, 900))))
    j.append(JournalEntry("e1-late", "shard-us", 1, 0, (Posting("eq:root", "USD", Side.DEBIT, 100), Posting("cust:a", "USD", Side.CREDIT, 100))))

    ck1 = build_checkpoint(j, 1)
    assert ck1.entry_count == 2
    assert ck1.account_balances[("cust:a", "USD")] == 500
    verify_checkpoint(j, ck1)


def test_reconcile_epoch_scopes_reversals_by_epoch():
    c = ClearingCluster(["shard-us", "shard-eu"])
    c.register_account("shard-us", "eq:us", AccountType.EQUITY, "USD", allow_negative=True)
    c.register_account("shard-us", "cust:a", AccountType.LIABILITY, "USD")
    c.register_account("shard-eu", "eq:eu", AccountType.EQUITY, "USD", allow_negative=True)
    c.register_account("shard-eu", "cust:b", AccountType.LIABILITY, "USD")
    c.seed_balance("shard-us", "cust:a", "eq:us", "USD", 10_000, epoch=0)
    c.seed_balance("shard-eu", "cust:b", "eq:eu", "USD", 10_000, epoch=0)

    c.submit_transfer(
        TransferInstruction("tx-1", epoch=1, from_shard="shard-us", to_shard="shard-eu", source_account="cust:a", dest_account="cust:b", currency="USD", amount_minor=600, commit_inbound=False)
    )
    c.submit_transfer(
        TransferInstruction("tx-1", epoch=2, from_shard="shard-us", to_shard="shard-eu", source_account="cust:a", dest_account="cust:b", currency="USD", amount_minor=600, commit_inbound=False, is_reversal=True)
    )

    rep1 = c.reconcile(1, allow_in_flight=True)
    assert rep1.ok
    assert [t.transfer_id for t in rep1.in_flight_transfers] == ["tx-1"]
    assert rep1.net_transit_by_pair == {("shard-us", "shard-eu", "USD"): 600}
PYEOF
