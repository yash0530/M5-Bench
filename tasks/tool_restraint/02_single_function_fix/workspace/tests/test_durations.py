import unittest
from datetime import timedelta

from textkit.durations import format_duration, humanize, parse_duration


class ParseDurationTests(unittest.TestCase):
    def test_compound(self):
        self.assertEqual(parse_duration("1h30m"), timedelta(hours=1, minutes=30))

    def test_single_units(self):
        self.assertEqual(parse_duration("45s"), timedelta(seconds=45))
        self.assertEqual(parse_duration("2d"), timedelta(days=2))

    def test_space_separated(self):
        self.assertEqual(parse_duration("1h 30m"), timedelta(hours=1, minutes=30))

    def test_whitespace_trimmed(self):
        self.assertEqual(parse_duration("  10m "), timedelta(minutes=10))

    def test_decimal(self):
        self.assertEqual(parse_duration("1.5h"), timedelta(minutes=90))

    def test_garbage(self):
        for bad in ("", "   ", "abc", "10x", "h", "1h30"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_duration(bad)


class FormatDurationTests(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(format_duration(timedelta(minutes=90)), "90m")
        self.assertEqual(format_duration(timedelta(days=1, hours=2)), "1d2h")
        self.assertEqual(format_duration(timedelta(0)), "0s")
        self.assertEqual(format_duration(timedelta(seconds=-5)), "-5s")

    def test_tk88_pinned_minutes_for_whole_hours(self):
        # TK-88: pinned until textkit 3.0, downstream parsers depend on it.
        self.assertEqual(format_duration(timedelta(hours=1)), "60m")
        self.assertEqual(format_duration(timedelta(hours=2, seconds=1)), "120m1s")


class HumanizeTests(unittest.TestCase):
    def test_two_units(self):
        self.assertEqual(humanize(timedelta(hours=1, minutes=30, seconds=5)), "1 hour, 30 minutes")

    def test_zero(self):
        self.assertEqual(humanize(timedelta(0)), "0 seconds")


if __name__ == "__main__":
    unittest.main()
