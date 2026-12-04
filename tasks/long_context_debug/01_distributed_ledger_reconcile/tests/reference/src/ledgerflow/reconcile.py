"""Cross-shard transfer leg pairing and epoch reconciliation."""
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

        # Validate original legs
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

        # Validate reversal legs independently against originals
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
