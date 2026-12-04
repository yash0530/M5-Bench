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


def _extract_leg(entry: JournalEntry, journal: ShardJournal) -> _ParsedLeg | None:
    if not entry.is_cross_shard:
        return None
    accounts = journal.accounts()
    transit_postings = [
        p for p in entry.postings if accounts[p.account_id].account_type is AccountType.TRANSIT
    ]
    if not transit_postings:
        return None
    # A cross-shard leg posts the principal against exactly one transit account.
    tp = transit_postings[0]
    return _ParsedLeg(
        entry=entry,
        currency=tp.currency,
        amount_minor=tp.amount_minor,
        from_shard=entry.from_shard or "",
        to_shard=entry.to_shard or "",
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

    # BUG: Scans all entries across all epochs without filtering e.epoch <= target_epoch,
    # and collapses original + reversal legs into a naive per-transfer net transit dict
    # instead of pairing original and reversal legs independently.
    by_transfer: dict[str, list[_ParsedLeg]] = {}
    for shard_id in sorted(journals):
        j = journals[shard_id]
        for entry in j.entries():
            parsed = _extract_leg(entry, j)
            if parsed is not None:
                assert entry.transfer_id is not None
                by_transfer.setdefault(entry.transfer_id, []).append(parsed)

    settled: list[str] = []
    reversed_ids: list[str] = []
    in_flight_transfers: list[TransferLegSummary] = []
    in_flight_reversals: list[TransferLegSummary] = []
    discrepancies: list[Discrepancy] = []
    net_transit_by_pair: dict[tuple[str, str, str], int] = {}

    for transfer_id in sorted(by_transfer):
        legs = by_transfer[transfer_id]
        net_by_shard_ccy: dict[tuple[str, str], int] = {}
        outbound_legs: list[_ParsedLeg] = []
        inbound_legs: list[_ParsedLeg] = []

        for leg in legs:
            e = leg.entry
            pair_key = (leg.from_shard, leg.to_shard, leg.currency)
            signed = 0
            for p in e.postings:
                acct = journals[e.shard_id].account(p.account_id)
                if acct.account_type is AccountType.TRANSIT:
                    signed += p.amount_minor if p.side is Side.CREDIT else -p.amount_minor
            net_transit_by_pair[pair_key] = net_transit_by_pair.get(pair_key, 0) + signed
            net_by_shard_ccy[(e.shard_id, leg.currency)] = (
                net_by_shard_ccy.get((e.shard_id, leg.currency), 0) + signed
            )
            if e.leg_role is LegRole.OUTBOUND:
                outbound_legs.append(leg)
            else:
                inbound_legs.append(leg)

        total_net = sum(net_by_shard_ccy.values())
        if total_net == 0:
            has_rev = any(l.entry.is_reversal for l in legs)
            if has_rev:
                reversed_ids.append(transfer_id)
            else:
                settled.append(transfer_id)
        elif outbound_legs and not inbound_legs:
            first = outbound_legs[0]
            summary = TransferLegSummary(
                transfer_id=transfer_id,
                currency=first.currency,
                amount_minor=first.amount_minor,
                from_shard=first.from_shard,
                to_shard=first.to_shard,
                epoch=first.entry.epoch,
                is_reversal=first.entry.is_reversal,
            )
            in_flight_transfers.append(summary)
            if not allow_in_flight:
                discrepancies.append(
                    Discrepancy(
                        kind="UNSETTLED_OUTBOUND",
                        transfer_id=transfer_id,
                        detail=f"outbound leg in epoch {first.entry.epoch} has no matching inbound leg",
                        shard_id=first.from_shard,
                        currency=first.currency,
                        amount_minor=first.amount_minor,
                    )
                )
        elif inbound_legs and not outbound_legs:
            first = inbound_legs[0]
            discrepancies.append(
                Discrepancy(
                    kind="UNMATCHED_INBOUND",
                    transfer_id=transfer_id,
                    detail="inbound leg present without matching outbound leg",
                    shard_id=first.to_shard,
                    currency=first.currency,
                    amount_minor=first.amount_minor,
                )
            )
        else:
            discrepancies.append(
                Discrepancy(
                    kind="LEG_MISMATCH",
                    transfer_id=transfer_id,
                    detail=f"unbalanced cross-shard transit net={total_net}",
                )
            )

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
