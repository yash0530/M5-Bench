"""Public smoke tests for sweepline (basic half-open intervals)."""

from sweepline import Interval, max_overlap, total_measure, union_intervals, weighted_skyline


def test_basic_union():
    ivs = [
        Interval(1, 3),
        Interval(2, 5),
        Interval(7, 9),
    ]
    assert union_intervals(ivs) == [Interval(1, 5), Interval(7, 9)]
    assert total_measure(ivs) == 6


def test_basic_skyline():
    ivs = [
        Interval(1, 4, weight=2),
        Interval(2, 6, weight=3),
    ]
    assert weighted_skyline(ivs) == [
        Interval(1, 2, True, False, 2),
        Interval(2, 4, True, False, 5),
        Interval(4, 6, True, False, 3),
    ]
    assert max_overlap(ivs) == (5, [Interval(2, 4, True, False, 5)])
