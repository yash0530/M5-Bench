"""Python ctypes tests for py/fastmetrics.py."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import py.fastmetrics as fm  # noqa: E402


class TestFastmetricsPy(unittest.TestCase):
    def test_large_i64_sum_and_mean(self):
        vals = [2_000_000_000, 2_000_000_000, 500_000_000, -500_000_000]
        self.assertEqual(fm.sum_i64(vals), 4_000_000_000)
        self.assertAlmostEqual(fm.mean_i64(vals), 1_000_000_000.0, places=6)

    def test_percentiles_and_stats(self):
        vals = [500, 100, 3_000_000_000, 200, 400, 150, 350, 250, 450, 300]
        st = fm.compute_stats(vals)
        self.assertEqual(st["count"], 10)
        self.assertEqual(st["sum"], 3_000_002_700)
        self.assertEqual(st["min"], 100)
        self.assertEqual(st["max"], 3_000_000_000)
        self.assertAlmostEqual(st["mean"], 300_000_270.0, places=6)
        self.assertEqual(st["p50"], 300)
        self.assertEqual(st["p95"], 3_000_000_000)


if __name__ == "__main__":
    res = unittest.main(verbosity=2, exit=False)
    sys.exit(0 if res.result.wasSuccessful() else 1)
