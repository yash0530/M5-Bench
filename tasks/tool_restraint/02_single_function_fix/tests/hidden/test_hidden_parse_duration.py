import unittest
from datetime import timedelta

from textkit.durations import format_duration, parse_duration

S = lambda x: timedelta(seconds=x)  # noqa: E731


class HiddenParseDuration(unittest.TestCase):
    VALID = {
        "250ms": S(0.25),
        "1s500ms": S(1.5),
        "2m 5s 10ms": S(125.01),
        "1d2h3m4s5ms": S(93784.005),
        "-1h30m": S(-5400),
        "-45s": S(-45),
        "-2d 12h": S(-216000),
        "90": S(90),
        "1.5": S(1.5),
        "-90": S(-90),
        " 0 ": S(0),
        "1H30M": S(5400),
        "10MS": S(0.01),
        "3D": S(259200),
        "1h30m": S(5400),
        "0.5m": S(30),
        "1m30s": S(90),
        "  7h  ": S(25200),
    }
    INVALID = [
        "", " ", "-", "--1h", "1h-30m", "1h 30m -5s", "+5s", "1h  30m", "30m1h", "1m1m", "1s1m", "5ms5s",
        "1.h", ".5h", "1e3s", "5 s", "1h30", "10x", "ms", "1hh", "1h,30m", "1h\t30m", "1µs", "abc",
        "1d1d", "- 1h", "-1h -30m",
    ]

    def test_valid(self):
        for text, expected in self.VALID.items():
            with self.subTest(text=text):
                self.assertEqual(parse_duration(text), expected)

    def test_invalid(self):
        for text in self.INVALID:
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_duration(text)

    def test_returns_timedelta(self):
        self.assertIsInstance(parse_duration("90"), timedelta)

    def test_roundtrip_with_formatter(self):
        for td in (S(0.25), S(5400), S(-3661.5), S(90061.001), S(3600)):
            with self.subTest(td=td):
                self.assertEqual(parse_duration(format_duration(td)), td)

    def test_formatter_untouched(self):
        # TK-88 behaviour must survive the patch release
        self.assertEqual(format_duration(timedelta(hours=1)), "60m")
        self.assertEqual(format_duration(S(-0.25)), "-250ms")


if __name__ == "__main__":
    unittest.main()
