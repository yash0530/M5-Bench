"""Global trial balance and cross-shard accounting conservation audits."""
from __future__ import annotations

from dataclasses import dataclass

from .journal import ShardJournal
from .models import AccountType, Side


@dataclass(frozen=True)
class TrialBalance:
    epoch_cutoff: int | None
    debits_by_currency: dict[str, int]
    credits_by_currency: dict[str, int]
    transit_net_by_currency: dict[str, int]
    is_balanced: bool


def compute_trial_balance(
    journals: dict[str, ShardJournal],
    *,
    epoch_cutoff: int | None = None,
) -> TrialBalance:
    """Aggregate debits, credits, and net transit across all shards."""
    debits: dict[str, int] = {}
    credits: dict[str, int] = {}
    transit_net: dict[str, int] = {}

    for shard_id in sorted(journals):
        j = journals[shard_id]
        accounts = j.accounts()
        for entry in j.entries():
            if epoch_cutoff is not None and entry.epoch > epoch_cutoff:
                continue
            for p in entry.postings:
                if p.side is Side.DEBIT:
                    debits[p.currency] = debits.get(p.currency, 0) + p.amount_minor
                else:
                    credits[p.currency] = credits.get(p.currency, 0) + p.amount_minor
                acct = accounts[p.account_id]
                if acct.account_type is AccountType.TRANSIT:
                    delta = p.amount_minor if p.side is Side.CREDIT else -p.amount_minor
                    transit_net[p.currency] = transit_net.get(p.currency, 0) + delta

    all_ccys = set(debits) | set(credits)
    balanced = all(debits.get(c, 0) == credits.get(c, 0) for c in all_ccys)
    return TrialBalance(
        epoch_cutoff=epoch_cutoff,
        debits_by_currency=dict(sorted(debits.items())),
        credits_by_currency=dict(sorted(credits.items())),
        transit_net_by_currency={k: v for k, v in sorted(transit_net.items()) if v != 0},
        is_balanced=balanced,
    )


def verify_global_conservation(
    journals: dict[str, ShardJournal],
    *,
    epoch_cutoff: int | None = None,
    require_zero_transit: bool = False,
) -> list[str]:
    """Return a list of invariant violation descriptions (empty if healthy)."""
    tb = compute_trial_balance(journals, epoch_cutoff=epoch_cutoff)
    issues: list[str] = []
    if not tb.is_balanced:
        issues.append(f"global debit/credit mismatch: {tb.debits_by_currency} vs {tb.credits_by_currency}")
    if require_zero_transit and tb.transit_net_by_currency:
        issues.append(f"non-zero residual transit balances: {tb.transit_net_by_currency}")
    return issues
