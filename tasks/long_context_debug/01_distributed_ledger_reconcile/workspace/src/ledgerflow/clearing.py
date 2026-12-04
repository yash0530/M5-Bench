"""Currency catalog, FX conversion, Hamilton allocation, and cross-shard leg builders."""
from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_EVEN
from pathlib import Path
from typing import Iterable, Sequence

from .errors import InvalidPostingError, UnknownCurrencyError
from .models import CurrencySpec, JournalEntry, LegRole, Posting, Side

_DEFAULT_SPECS_PATH = Path(__file__).resolve().parents[2] / "specs" / "currencies.json"


class CurrencyRegistry:
    """Loads and exposes ISO currency precision and clearing metadata."""

    def __init__(self, specs: dict[str, CurrencySpec]) -> None:
        self._specs = dict(specs)

    @classmethod
    def from_json(cls, path: Path | str | None = None) -> "CurrencyRegistry":
        p = Path(path) if path is not None else _DEFAULT_SPECS_PATH
        raw = json.loads(p.read_text(encoding="utf-8"))
        specs: dict[str, CurrencySpec] = {}
        for code, cfg in raw["currencies"].items():
            specs[code] = CurrencySpec(
                code=code,
                minor_unit_exponent=int(cfg["minor_unit_exponent"]),
                settlement_cutoff_epochs=int(cfg["settlement_cutoff_epochs"]),
                clearing_transit_prefix=str(cfg["clearing_transit_prefix"]),
            )
        return cls(specs)

    def get(self, code: str) -> CurrencySpec:
        if code not in self._specs:
            raise UnknownCurrencyError(f"unsupported currency: {code!r}")
        return self._specs[code]

    def has(self, code: str) -> bool:
        return code in self._specs

    def codes(self) -> tuple[str, ...]:
        return tuple(sorted(self._specs))

    def to_minor(self, amount: Decimal | str, currency: str) -> int:
        spec = self.get(currency)
        d = Decimal(str(amount))
        scale = Decimal(10) ** spec.minor_unit_exponent
        quantized = (d * scale).quantize(Decimal("1"), rounding=ROUND_HALF_EVEN)
        return int(quantized)

    def from_minor(self, amount_minor: int, currency: str) -> Decimal:
        spec = self.get(currency)
        scale = Decimal(10) ** spec.minor_unit_exponent
        return Decimal(amount_minor) / scale


def transit_account_id(currency: str, from_shard: str, to_shard: str) -> str:
    return f"transit:{currency}:{from_shard}->{to_shard}"


def allocate_hamilton(total_minor: int, weights: Sequence[int]) -> list[int]:
    """Split ``total_minor`` across positive weights using largest-remainder allocation.

    Guarantees exact conservation (``sum(result) == total_minor``) and deterministic
    tie-breaking by earliest index.
    """
    if total_minor < 0:
        raise ValueError("total_minor must be non-negative")
    if not weights:
        raise ValueError("weights must be non-empty")
    if any(w < 0 for w in weights):
        raise ValueError("weights must be non-negative")
    total_w = sum(weights)
    if total_w <= 0:
        raise ValueError("sum of weights must be strictly positive")

    quotas = [total_minor * w for w in weights]
    floors = [q // total_w for q in quotas]
    remainders = [q % total_w for q in quotas]
    leftover = total_minor - sum(floors)
    order = sorted(range(len(weights)), key=lambda i: (-remainders[i], i))
    result = list(floors)
    for idx in order[:leftover]:
        result[idx] += 1
    return result


@dataclass(frozen=True)
class FXQuote:
    base_currency: str
    quote_currency: str
    rate: Decimal
    spread_bps: int = 0


def convert_minor(
    amount_minor: int,
    quote: FXQuote,
    registry: CurrencyRegistry,
) -> int:
    """Convert ``amount_minor`` from ``base_currency`` to ``quote_currency`` via exact Decimal."""
    if amount_minor <= 0:
        raise InvalidPostingError("amount_minor must be positive for FX conversion")
    base_spec = registry.get(quote.base_currency)
    quote_spec = registry.get(quote.quote_currency)
    major_base = Decimal(amount_minor) / (Decimal(10) ** base_spec.minor_unit_exponent)
    effective_rate = quote.rate * (Decimal(10000 - quote.spread_bps) / Decimal(10000))
    major_quote = major_base * effective_rate
    target_minor = (major_quote * (Decimal(10) ** quote_spec.minor_unit_exponent)).quantize(
        Decimal("1"), rounding=ROUND_HALF_EVEN
    )
    converted = int(target_minor)
    if converted <= 0:
        raise InvalidPostingError("FX conversion yielded non-positive minor units")
    return converted


def build_cross_shard_legs(
    *,
    transfer_id: str,
    epoch: int,
    from_shard: str,
    to_shard: str,
    source_account: str,
    dest_account: str,
    currency: str,
    amount_minor: int,
    fee_account: str | None = None,
    fee_minor: int = 0,
    is_reversal: bool = False,
) -> tuple[JournalEntry, JournalEntry]:
    """Construct balanced (outbound_template, inbound_template) entries with ``seq=0``."""
    if from_shard == to_shard:
        raise InvalidPostingError("cross-shard transfer requires distinct shards")
    if amount_minor <= 0 or fee_minor < 0:
        raise InvalidPostingError("invalid transfer or fee amount")

    t_acct = transit_account_id(currency, from_shard, to_shard)
    suffix = ":rev" if is_reversal else ""
    out_side_src = Side.CREDIT if is_reversal else Side.DEBIT
    out_side_tr = Side.DEBIT if is_reversal else Side.CREDIT
    in_side_tr = Side.CREDIT if is_reversal else Side.DEBIT
    in_side_dst = Side.DEBIT if is_reversal else Side.CREDIT

    out_postings: list[Posting] = [
        Posting(account_id=source_account, currency=currency, side=out_side_src, amount_minor=amount_minor),
        Posting(account_id=t_acct, currency=currency, side=out_side_tr, amount_minor=amount_minor),
    ]
    if fee_minor > 0:
        if not fee_account:
            raise InvalidPostingError("fee_account is required when fee_minor > 0")
        out_postings.append(
            Posting(account_id=source_account, currency=currency, side=out_side_src, amount_minor=fee_minor, memo="fee")
        )
        out_postings.append(
            Posting(account_id=fee_account, currency=currency, side=out_side_tr, amount_minor=fee_minor, memo="fee")
        )

    in_postings: list[Posting] = [
        Posting(account_id=t_acct, currency=currency, side=in_side_tr, amount_minor=amount_minor),
        Posting(account_id=dest_account, currency=currency, side=in_side_dst, amount_minor=amount_minor),
    ]

    outbound = JournalEntry(
        entry_id=f"{transfer_id}:out{suffix}",
        shard_id=from_shard,
        epoch=epoch,
        seq=0,
        postings=tuple(out_postings),
        idempotency_key=f"idem:{transfer_id}:out{suffix}",
        transfer_id=transfer_id,
        leg_role=LegRole.OUTBOUND,
        from_shard=from_shard,
        to_shard=to_shard,
        is_reversal=is_reversal,
    )
    inbound = JournalEntry(
        entry_id=f"{transfer_id}:in{suffix}",
        shard_id=to_shard,
        epoch=epoch,
        seq=0,
        postings=tuple(in_postings),
        idempotency_key=f"idem:{transfer_id}:in{suffix}",
        transfer_id=transfer_id,
        leg_role=LegRole.INBOUND,
        from_shard=from_shard,
        to_shard=to_shard,
        is_reversal=is_reversal,
    )
    return outbound, inbound


def split_fee_postings(
    *,
    payer_account: str,
    currency: str,
    total_fee_minor: int,
    recipients: Iterable[tuple[str, int]],
) -> list[Posting]:
    """Allocate a total fee across weighted recipient revenue accounts."""
    pairs = list(recipients)
    shares = allocate_hamilton(total_fee_minor, [w for _, w in pairs])
    postings = [
        Posting(account_id=payer_account, currency=currency, side=Side.DEBIT, amount_minor=total_fee_minor, memo="fee_total")
    ]
    for (acct_id, _), share in zip(pairs, shares):
        if share > 0:
            postings.append(
                Posting(account_id=acct_id, currency=currency, side=Side.CREDIT, amount_minor=share, memo="fee_share")
            )
    return postings
