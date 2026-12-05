"""Currency minor-unit Decimal conversion and banker's half-even rounding."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_EVEN

from .errors import UnknownCurrencyError
from .models import CurrencySpec


def get_currency_spec(ccy: str, currencies: dict[str, CurrencySpec]) -> CurrencySpec:
    """Return CurrencySpec or raise UnknownCurrencyError."""
    if ccy not in currencies:
        raise UnknownCurrencyError(f"unknown currency: {ccy!r}")
    return currencies[ccy]


def to_major(minor: int, ccy: str, currencies: dict[str, CurrencySpec]) -> Decimal:
    """Convert integer minor units into major currency Decimal."""
    spec = get_currency_spec(ccy, currencies)
    return Decimal(minor) / (Decimal(10) ** spec.minor_digits)


def round_minor_decimal(amount_minor: Decimal) -> int:
    """Round a Decimal minor-unit quantity to an integer using ROUND_HALF_EVEN."""
    return int(amount_minor.quantize(Decimal("1"), rounding=ROUND_HALF_EVEN))


def to_minor_half_even(major: Decimal | str | int, ccy: str, currencies: dict[str, CurrencySpec]) -> int:
    """Convert a major-unit quantity to integer minor units using ROUND_HALF_EVEN."""
    spec = get_currency_spec(ccy, currencies)
    major_dec = major if isinstance(major, Decimal) else Decimal(str(major))
    scaled = major_dec * (Decimal(10) ** spec.minor_digits)
    return round_minor_decimal(scaled)
