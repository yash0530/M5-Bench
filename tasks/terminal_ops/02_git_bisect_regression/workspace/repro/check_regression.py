#!/usr/bin/env python3
"""Reproducer for the ledgercalc tax-after-discount + ROUND_HALF_UP regression."""
from __future__ import annotations

import sys
from pathlib import Path


def main() -> int:
    repo_dir = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    sys.path.insert(0, str(repo_dir))
    try:
        from ledgercalc.models import LineItem
        from ledgercalc.pricing import compute_invoice
    except Exception as exc:
        print(f"FAIL: import error: {exc}", file=sys.stderr)
        return 1

    cases = [
        (
            "coupon_before_tax",
            compute_invoice([LineItem("A", 1, 1000)], coupon={"percent": 20}, tax_rate=0.10),
            {"subtotal_cents": 1000, "discount_cents": 200, "tax_cents": 80, "total_cents": 880},
        ),
        (
            "half_cent_tie_round_half_up",
            compute_invoice([LineItem("B", 1, 105)], tax_rate=0.10),
            {"subtotal_cents": 105, "discount_cents": 0, "tax_cents": 11, "total_cents": 116},
        ),
        (
            "fixed_coupon_and_half_cent_tie",
            compute_invoice([LineItem("C", 1, 505)], coupon={"fixed_cents": 200}, tax_rate=0.10),
            {"subtotal_cents": 505, "discount_cents": 200, "tax_cents": 31, "total_cents": 336},
        ),
    ]
    for name, got, exp in cases:
        if got != exp:
            print(f"FAIL [{name}]: expected {exp}, got {got}", file=sys.stderr)
            return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
