"""Currency minor-unit Decimal conversion and banker's half-even rounding."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from .errors import UnknownCurrencyError
from .models import CurrencySpec


def get_currency_spec(ccy: str, currencies: dict[str, CurrencySpec]) -> CurrencySpec:
    """Return CurrencySpec or raise UnknownCurrencyError."""
    if ccy not in currencies:
        raise UnknownCurrencyError(f"unknown currency: {ccy!r}")
    return currencies[ccy]


def to_major(minor: int, ccy: str, currencies: dict[str, CurrencySpec]) -> Decimal:
    """Convert integer minor units into major currency Decimal."""
    # BUG: silently defaults unknown currencies to 2 decimal places instead of raising UnknownCurrencyError.
    digits = currencies[ccy].minor_digits if ccy in currencies else 2
    return Decimal(minor) / (Decimal(10) ** digits)


def round_minor_decimal(amount_minor: Decimal) -> int:
    """Round a Decimal minor-unit quantity to an integer using ROUND_HALF_EVEN."""
    # BUG: uses ROUND_HALF_UP instead of banker's ROUND_HALF_EVEN.
    return int(amount_minor.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def to_minor_half_even(major: Decimal | str | float, ccy: str, currencies: dict[str, CurrencySpec]) -> int:
    """Convert a major-unit quantity to integer minor units using ROUND_HALF_EVEN."""
    digits = currencies[ccy].minor_digits if ccy in currencies else 2
    scaled = Decimal(str(major)) * (Decimal(10) ** digits)
    return round_minor_decimal(scaled)
