"""Deterministic multi-shard batch simulation driver."""
from __future__ import annotations

from dataclasses import dataclass

from .checkpoint import build_checkpoint
from .clearing import CurrencyRegistry, build_cross_shard_legs, transit_account_id
from .journal import ShardJournal
from .models import Account, AccountType, JournalEntry, Posting, ReconciliationReport, ShardCheckpoint, Side
from .reconcile import reconcile_epoch


@dataclass(frozen=True)
class TransferInstruction:
    transfer_id: str
    epoch: int
    from_shard: str
    to_shard: str
    source_account: str
    dest_account: str
    currency: str
    amount_minor: int
    commit_outbound: bool = True
    commit_inbound: bool = True
    outbound_epoch: int | None = None
    inbound_epoch: int | None = None
    is_reversal: bool = False


class ClearingCluster:
    """Convenience harness managing multiple ShardJournals and checkpoints."""

    def __init__(self, shard_ids: list[str] | tuple[str, ...], registry: CurrencyRegistry | None = None) -> None:
        self.registry = registry or CurrencyRegistry.from_json()
        self.journals: dict[str, ShardJournal] = {
            sid: ShardJournal(sid, registry=self.registry) for sid in shard_ids
        }

    def register_account(
        self,
        shard_id: str,
        account_id: str,
        account_type: AccountType,
        currency: str,
        *,
        allow_negative: bool = False,
    ) -> Account:
        acct = Account(
            account_id=account_id,
            shard_id=shard_id,
            account_type=account_type,
            currency=currency,
            allow_negative=allow_negative,
        )
        self.journals[shard_id].register_account(acct)
        return acct

    def seed_balance(self, shard_id: str, account_id: str, equity_account_id: str, currency: str, amount_minor: int, epoch: int = 0) -> JournalEntry:
        j = self.journals[shard_id]
        entry = JournalEntry(
            entry_id=f"seed:{shard_id}:{account_id}:{j.head_seq() + 1}",
            shard_id=shard_id,
            epoch=epoch,
            seq=0,
            postings=(
                Posting(account_id=equity_account_id, currency=currency, side=Side.DEBIT, amount_minor=amount_minor),
                Posting(account_id=account_id, currency=currency, side=Side.CREDIT, amount_minor=amount_minor),
            ),
        )
        return j.append(entry)

    def submit_transfer(self, instr: TransferInstruction) -> tuple[JournalEntry | None, JournalEntry | None]:
        t_acct = transit_account_id(instr.currency, instr.from_shard, instr.to_shard)
        self.journals[instr.from_shard].ensure_transit_account(t_acct, instr.currency)
        self.journals[instr.to_shard].ensure_transit_account(t_acct, instr.currency)

        out_tpl, in_tpl = build_cross_shard_legs(
            transfer_id=instr.transfer_id,
            epoch=instr.epoch,
            from_shard=instr.from_shard,
            to_shard=instr.to_shard,
            source_account=instr.source_account,
            dest_account=instr.dest_account,
            currency=instr.currency,
            amount_minor=instr.amount_minor,
            is_reversal=instr.is_reversal,
        )
        out_res: JournalEntry | None = None
        in_res: JournalEntry | None = None
        if instr.commit_outbound:
            if instr.outbound_epoch is not None:
                from dataclasses import replace
                out_tpl = replace(out_tpl, epoch=instr.outbound_epoch)
            out_res = self.journals[instr.from_shard].append(out_tpl)
        if instr.commit_inbound:
            if instr.inbound_epoch is not None:
                from dataclasses import replace
                in_tpl = replace(in_tpl, epoch=instr.inbound_epoch)
            in_res = self.journals[instr.to_shard].append(in_tpl)
        return out_res, in_res

    def build_all_checkpoints(self, epoch: int) -> dict[str, ShardCheckpoint]:
        return {sid: build_checkpoint(j, epoch) for sid, j in sorted(self.journals.items())}

    def reconcile(self, epoch: int, *, allow_in_flight: bool = True) -> ReconciliationReport:
        ckpts = self.build_all_checkpoints(epoch)
        return reconcile_epoch(self.journals, ckpts, epoch, allow_in_flight=allow_in_flight)
