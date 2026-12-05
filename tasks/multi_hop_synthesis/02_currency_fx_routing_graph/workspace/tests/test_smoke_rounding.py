"""Smoke tests for basic currency minor-unit conversions."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from meridian_fx import load_currencies, to_major, to_minor_half_even


SPECS_DIR = Path(__file__).resolve().parents[1] / "specs"


def test_smoke_major_and_minor_conversions():
    currencies = load_currencies(SPECS_DIR / "currencies.json")
    assert to_major(12550, "USD", currencies) == Decimal("125.50")
    assert to_major(1500, "JPY", currencies) == Decimal("1500")
    assert to_minor_half_even(Decimal("10.234"), "USD", currencies) == 1023
    assert to_minor_half_even(Decimal("100.2"), "JPY", currencies) == 100
