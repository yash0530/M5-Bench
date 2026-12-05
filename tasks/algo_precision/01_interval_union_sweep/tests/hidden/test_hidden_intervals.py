"""Hidden property, edge-case, and O(n log n) complexity tests for sweepline."""

import random
import time

import pytest

from sweepline import Interval, max_overlap, total_measure, union_intervals, weighted_skyline


def _contains(iv: Interval, x: float) -> bool:
    if iv.is_empty():
        return False
    if x < iv.start or x > iv.end:
        return False
    if x == iv.start and not iv.left_closed:
        return False
    if x == iv.end and not iv.right_closed:
        return False
    return True


def _eval_weight(ivs: list[Interval], x: float) -> int:
    return sum(iv.weight for iv in ivs if _contains(iv, x))


def _assert_canonical(out: list[Interval], require_unit_weight: bool = False) -> None:
    for i, iv in enumerate(out):
        assert not iv.is_empty(), f"empty interval in output: {iv}"
        if require_unit_weight:
            assert iv.weight == 1
        else:
            assert iv.weight != 0
        if i > 0:
            prev = out[i - 1]
            assert prev.end <= iv.start, f"unsorted/overlapping: {prev}, {iv}"
            if prev.end == iv.start:
                # Must not be touching without a gap unless weights differ
                if require_unit_weight or prev.weight == iv.weight:
                    assert not (prev.right_closed or iv.left_closed), (
                        f"adjacent mergeable intervals not merged: {prev}, {iv}"
                    )


def test_degenerate_and_boundary_matrix():
    assert union_intervals([]) == []
    assert union_intervals([Interval(5, 5, True, False), Interval(5, 5, False, True), Interval(5, 5, False, False)]) == []
    assert union_intervals([Interval(5, 5, True, True)]) == [Interval(5, 5, True, True)]
    assert total_measure([Interval(5, 5, True, True)]) == 0

    with pytest.raises(ValueError):
        Interval(5, 4)

    # Bridging open intervals via point
    assert union_intervals([Interval(0, 5, False, False), Interval(5, 5, True, True), Interval(5, 10, False, False)]) == [
        Interval(0, 10, False, False)
    ]
    # Without bridging point
    assert union_intervals([Interval(0, 5, False, False), Interval(5, 10, False, False)]) == [
        Interval(0, 5, False, False),
        Interval(5, 10, False, False),
    ]
    # Point absorbed at left/right end
    assert union_intervals([Interval(1, 5, False, False), Interval(1, 1, True, True), Interval(5, 5, True, True)]) == [
        Interval(1, 5, True, True)
    ]


def test_skyline_exact_cancellations_and_spikes():
    ivs = [
        Interval(0, 10, True, True, weight=3),
        Interval(2, 8, False, False, weight=-3),
        Interval(5, 5, True, True, weight=10),
        Interval(10, 12, False, True, weight=3),
    ]
    sky = weighted_skyline(ivs)
    _assert_canonical(sky)
    assert sky == [
        Interval(0, 2, True, True, 3),
        Interval(5, 5, True, True, 10),
        Interval(8, 12, True, True, 3),
    ]
    assert max_overlap(ivs) == (10, [Interval(5, 5, True, True, 10)])

    # Total cancellation
    assert weighted_skyline([Interval(1, 5, True, False, 4), Interval(1, 5, True, False, -4)]) == []
    assert max_overlap([Interval(1, 5, True, False, 4), Interval(1, 5, True, False, -4)]) == (0, [])


def test_randomized_differential_against_sample_oracle():
    rng = random.Random(202601)
    for _ in range(400):
        n = rng.randint(0, 18)
        ivs: list[Interval] = []
        for _ in range(n):
            a = rng.randint(-6, 6)
            b = rng.randint(a, 6)
            lc = rng.choice([True, False])
            rc = rng.choice([True, False])
            w = rng.randint(-3, 4)
            ivs.append(Interval(a, b, lc, rc, w))

        u = union_intervals(ivs)
        _assert_canonical(u, require_unit_weight=True)
        sky = weighted_skyline(ivs)
        _assert_canonical(sky, require_unit_weight=False)

        # Sample every integer and half-integer point in [-7, 7]
        for half_x in range(-14, 15):
            x = half_x / 2.0
            in_raw = any(_contains(iv, x) for iv in ivs)
            in_union = any(_contains(iv, x) for iv in u)
            assert in_union == in_raw, f"union mismatch at x={x} for {ivs}"

            raw_w = _eval_weight(ivs, x)
            sky_w = _eval_weight(sky, x)
            assert sky_w == raw_w, f"skyline mismatch at x={x}: {sky_w} != {raw_w}"

        # Verify total_measure matches sum of covered half-open unit steps
        expected_measure = sum(
            1 for k in range(-6, 6) if any(_contains(iv, k + 0.5) for iv in ivs)
        )
        assert total_measure(ivs) == expected_measure


def test_scale_100k_onlogn_performance_gate():
    rng = random.Random(99991)

    def gen_intervals(count: int) -> list[Interval]:
        out = []
        for _ in range(count):
            a = rng.randint(0, 50_000)
            b = a + rng.randint(0, 500)
            out.append(
                Interval(
                    a,
                    b,
                    rng.choice([True, False]),
                    rng.choice([True, False]),
                    rng.randint(1, 10),
                )
            )
        return out

    # Fast-fail O(n^2) gate at n=15_000 before running full n=100_000
    med = gen_intervals(15_000)
    t0 = time.perf_counter()
    sky_med = weighted_skyline(med)
    union_med = union_intervals(med)
    dt_med = time.perf_counter() - t0
    assert sky_med and union_med
    assert dt_med < 0.35, f"O(n^2) detected at n=15,000: {dt_med:.3f}s"

    # Full n=100,000 gate
    large = gen_intervals(100_000)
    t1 = time.perf_counter()
    u = union_intervals(large)
    sky = weighted_skyline(large)
    m, top = max_overlap(large)
    dt_large = time.perf_counter() - t1

    _assert_canonical(u, require_unit_weight=True)
    _assert_canonical(sky, require_unit_weight=False)
    assert m > 0 and len(top) > 0
    assert dt_large < 3.0, f"n=100,000 sweep took too long: {dt_large:.3f}s"
