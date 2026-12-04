"""Batch clearing ingestion and fee-schedule application."""
from __future__ import annotations

import json
from dataclasses import dataclass

from .clearing import CurrencyRegistry, FXQuote, build_cross_shard_legs, convert_minor, split_fee_postings, transit_account_id
from .errors import InvalidPostingError
from .journal import ShardJournal
from .models import Account, AccountType, JournalEntry, Posting, Side


@dataclass(frozen=True)
class BatchTransferRequest:
    transfer_id: str
    epoch: int
    from_shard: str
    to_shard: str
    source_account: str
    dest_account: str
    currency: str
    amount_minor: int
    fee_minor: int = 0
    fee_recipients: tuple[tuple[str, int], ...] = ()
    is_reversal: bool = False


@dataclass(frozen=True)
class BatchExecutionSummary:
    batch_id: str
    committed_entries: tuple[JournalEntry, ...]
    total_principal_by_currency: dict[str, int]
    total_fees_by_currency: dict[str, int]


def parse_batch_json(raw_json: str) -> tuple[str, list[BatchTransferRequest]]:
    """Parse a JSON clearing batch payload into validated BatchTransferRequest items."""
    doc = json.loads(raw_json)
    if not isinstance(doc, dict) or "batch_id" not in doc or "transfers" not in doc:
        raise InvalidPostingError("batch JSON must contain 'batch_id' and 'transfers'")
    batch_id = str(doc["batch_id"])
    requests: list[BatchTransferRequest] = []
    for item in doc["transfers"]:
        recipients = tuple((str(r["account_id"]), int(r["weight"])) for r in item.get("fee_recipients", []))
        requests.append(
            BatchTransferRequest(
                transfer_id=str(item["transfer_id"]),
                epoch=int(item["epoch"]),
                from_shard=str(item["from_shard"]),
                to_shard=str(item["to_shard"]),
                source_account=str(item["source_account"]),
                dest_account=str(item["dest_account"]),
                currency=str(item["currency"]),
                amount_minor=int(item["amount_minor"]),
                fee_minor=int(item.get("fee_minor", 0)),
                fee_recipients=recipients,
                is_reversal=bool(item.get("is_reversal", False)),
            )
        )
    return batch_id, requests


def apply_clearing_batch(
    batch_id: str,
    requests: list[BatchTransferRequest],
    journals: dict[str, ShardJournal],
    *,
    commit_inbound: bool = True,
) -> BatchExecutionSummary:
    """Apply a sequence of BatchTransferRequest objects across shard journals."""
    committed: list[JournalEntry] = []
    principal_totals: dict[str, int] = {}
    fee_totals: dict[str, int] = {}

    for req in requests:
        if req.from_shard not in journals or req.to_shard not in journals:
            raise InvalidPostingError(f"unknown shard in transfer {req.transfer_id}")
        t_acct = transit_account_id(req.currency, req.from_shard, req.to_shard)
        journals[req.from_shard].ensure_transit_account(t_acct, req.currency)
        journals[req.to_shard].ensure_transit_account(t_acct, req.currency)

        out_tpl, in_tpl = build_cross_shard_legs(
            transfer_id=req.transfer_id,
            epoch=req.epoch,
            from_shard=req.from_shard,
            to_shard=req.to_shard,
            source_account=req.source_account,
            dest_account=req.dest_account,
            currency=req.currency,
            amount_minor=req.amount_minor,
            is_reversal=req.is_reversal,
        )
        committed.append(journals[req.from_shard].append(out_tpl))
        if commit_inbound:
            committed.append(journals[req.to_shard].append(in_tpl))

        if req.fee_minor > 0 and req.fee_recipients and not req.is_reversal:
            fee_postings = split_fee_postings(
                payer_account=req.source_account,
                currency=req.currency,
                total_fee_minor=req.fee_minor,
                recipients=req.fee_recipients,
            )
            fee_entry = JournalEntry(
                entry_id=f"{req.transfer_id}:fee",
                shard_id=req.from_shard,
                epoch=req.epoch,
                seq=0,
                postings=tuple(fee_postings),
                idempotency_key=f"idem:{req.transfer_id}:fee",
            )
            committed.append(journals[req.from_shard].append(fee_entry))
            fee_totals[req.currency] = fee_totals.get(req.currency, 0) + req.fee_minor

        principal_totals[req.currency] = principal_totals.get(req.currency, 0) + req.amount_minor

    return BatchExecutionSummary(
        batch_id=batch_id,
        committed_entries=tuple(committed),
        total_principal_by_currency=principal_totals,
        total_fees_by_currency=fee_totals,
    )


def execute_fx_swap(
    *,
    swap_id: str,
    shard_id: str,
    epoch: int,
    journal: ShardJournal,
    customer_base_acct: str,
    customer_quote_acct: str,
    house_base_acct: str,
    house_quote_acct: str,
    base_amount_minor: int,
    quote: FXQuote,
    registry: CurrencyRegistry | None = None,
) -> JournalEntry:
    """Commit a multi-currency FX swap entry on a single shard."""
    reg = registry or journal.registry
    quote_minor = convert_minor(base_amount_minor, quote, reg)
    entry = JournalEntry(
        entry_id=f"fx:{swap_id}",
        shard_id=shard_id,
        epoch=epoch,
        seq=0,
        idempotency_key=f"idem:fx:{swap_id}",
        postings=(
            Posting(customer_base_acct, quote.base_currency, Side.DEBIT, base_amount_minor, memo="fx_sell"),
            Posting(house_base_acct, quote.base_currency, Side.CREDIT, base_amount_minor, memo="fx_desk_in"),
            Posting(house_quote_acct, quote.quote_currency, Side.DEBIT, quote_minor, memo="fx_desk_out"),
            Posting(customer_quote_acct, quote.quote_currency, Side.CREDIT, quote_minor, memo="fx_buy"),
        ),
    )
    return journal.append(entry)
