"""Epoch-scoped shard checkpoint construction and verification."""
from __future__ import annotations

from .codec import compute_merkle_root
from .errors import CheckpointDigestError
from .journal import ShardJournal, signed_delta
from .models import AccountType, ShardCheckpoint, Side


def _compute_checkpoint_fields(
    journal: ShardJournal,
    entries: list,
    epoch: int,
) -> ShardCheckpoint:
    accounts = journal.accounts()
    account_balances: dict[tuple[str, str], int] = {
        (acct.account_id, acct.currency): 0 for acct in accounts.values()
    }
    gross_volume: dict[str, int] = {}
    transit_net: dict[str, int] = {}

    for entry in entries:
        for p in entry.postings:
            acct = accounts[p.account_id]
            key = (p.account_id, p.currency)
            account_balances[key] = account_balances.get(key, 0) + signed_delta(
                acct.account_type, p.side, p.amount_minor
            )
            if p.side is Side.DEBIT:
                gross_volume[p.currency] = gross_volume.get(p.currency, 0) + p.amount_minor
            if acct.account_type is AccountType.TRANSIT:
                delta = p.amount_minor if p.side is Side.CREDIT else -p.amount_minor
                transit_net[p.currency] = transit_net.get(p.currency, 0) + delta

    cutoff_seq = max((e.seq for e in entries), default=0)
    return ShardCheckpoint(
        shard_id=journal.shard_id,
        epoch=epoch,
        cutoff_seq=cutoff_seq,
        entry_count=len(entries),
        merkle_root=compute_merkle_root(entries),
        account_balances=account_balances,
        gross_volume_by_currency=gross_volume,
        transit_net_by_currency=transit_net,
    )


def _select_checkpoint_entries(journal: ShardJournal, target_epoch: int) -> list:
    all_entries = journal.entries()
    eligible = [e for e in all_entries if e.epoch <= target_epoch]
    if not eligible:
        return []
    cutoff_seq = max(e.seq for e in eligible)
    # BUG: Assumes commit seq is monotonic with epoch; interleaved future-epoch
    # entries with seq <= cutoff_seq leak into the target_epoch checkpoint.
    return [e for e in all_entries if e.seq <= cutoff_seq]


def build_checkpoint(journal: ShardJournal, target_epoch: int) -> ShardCheckpoint:
    """Build a deterministic ShardCheckpoint for ``target_epoch``."""
    if target_epoch < 0:
        raise ValueError("target_epoch must be non-negative")
    selected = _select_checkpoint_entries(journal, target_epoch)
    return _compute_checkpoint_fields(journal, selected, target_epoch)


def verify_checkpoint(journal: ShardJournal, checkpoint: ShardCheckpoint) -> None:
    """Verify ``checkpoint`` against ``journal`` at ``checkpoint.epoch``."""
    if checkpoint.shard_id != journal.shard_id:
        raise CheckpointDigestError(
            f"checkpoint shard {checkpoint.shard_id} != journal shard {journal.shard_id}"
        )
    selected = _select_checkpoint_entries(journal, checkpoint.epoch)
    expected = _compute_checkpoint_fields(journal, selected, checkpoint.epoch)

    if checkpoint.cutoff_seq != expected.cutoff_seq:
        raise CheckpointDigestError(
            f"shard {journal.shard_id} epoch {checkpoint.epoch}: cutoff_seq {checkpoint.cutoff_seq} != {expected.cutoff_seq}"
        )
    if checkpoint.entry_count != expected.entry_count:
        raise CheckpointDigestError(
            f"shard {journal.shard_id} epoch {checkpoint.epoch}: entry_count {checkpoint.entry_count} != {expected.entry_count}"
        )
    if checkpoint.merkle_root != expected.merkle_root:
        raise CheckpointDigestError(
            f"shard {journal.shard_id} epoch {checkpoint.epoch}: merkle_root mismatch"
        )
    if checkpoint.account_balances != expected.account_balances:
        raise CheckpointDigestError(
            f"shard {journal.shard_id} epoch {checkpoint.epoch}: account_balances mismatch"
        )
    if checkpoint.transit_net_by_currency != expected.transit_net_by_currency:
        raise CheckpointDigestError(
            f"shard {journal.shard_id} epoch {checkpoint.epoch}: transit_net_by_currency mismatch"
        )
