"""Hidden ground truth for pinpoint pre-release precedence (SemVer 2.0.0 §11)."""
import itertools
import random

import pytest

from pinpoint import Range, Version, max_satisfying, resolve, sort_versions

CHAIN = [
    "1.0.0-0", "1.0.0-1", "1.0.0-2", "1.0.0-10", "1.0.0-18446744073709551615", "1.0.0-18446744073709551616",
    "1.0.0--", "1.0.0--x", "1.0.0-0a", "1.0.0-A", "1.0.0-Z", "1.0.0-a",
    "1.0.0-alpha", "1.0.0-alpha.0", "1.0.0-alpha.1", "1.0.0-alpha.2", "1.0.0-alpha.10",
    "1.0.0-alpha.10.0", "1.0.0-alpha.-", "1.0.0-alpha.beta", "1.0.0-alpha.beta.1",
    "1.0.0-beta", "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-beta.11.a", "1.0.0-rc.1", "1.0.0-rc.9",
    "1.0.0-rc.10", "1.0.0-rc.100", "1.0.0-rc1", "1.0.0", "1.0.1-0", "1.0.1",
]


def test_total_order_matches_spec():
    parsed = [Version.parse(v) for v in CHAIN]
    for (i, a), (j, b) in itertools.product(enumerate(parsed), repeat=2):
        assert (a < b) == (i < j), (str(a), str(b))
        assert (a == b) == (i == j), (str(a), str(b))
        assert (a > b) == (i > j), (str(a), str(b))


def test_sorting_shuffled():
    rng = random.Random(11)
    for _ in range(25):
        shuffled = CHAIN[:]
        rng.shuffle(shuffled)
        assert sort_versions(shuffled) == CHAIN
        assert sort_versions(shuffled, reverse=True) == CHAIN[::-1]


def test_semver_org_example():
    chain = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2",
             "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0"]
    assert sort_versions(list(reversed(chain))) == chain


def test_build_metadata_still_ignored():
    assert Version.parse("1.0.0-rc.10+b.1") == Version.parse("1.0.0-rc.10+b.2")
    assert hash(Version.parse("1.0.0-rc.10+x")) == hash(Version.parse("1.0.0-rc.10"))
    assert Version.parse("1.0.0-rc.2+zzz") < Version.parse("1.0.0-rc.10+aaa")


def test_max_satisfying_with_double_digit_rcs():
    rcs = [f"2.0.0-rc.{n}" for n in (1, 2, 3, 9, 10, 11, 12)]
    assert max_satisfying(rcs + ["1.9.0"], ">=2.0.0-rc.2 <2.0.0") == "2.0.0-rc.12"
    assert max_satisfying(rcs, ">2.0.0-rc.9 <=2.0.0-rc.11") == "2.0.0-rc.11"
    assert max_satisfying(rcs, "<2.0.0-rc.10 >=2.0.0-rc.1") == "2.0.0-rc.9"
    assert max_satisfying(rcs, "2.0.0-rc.10") == "2.0.0-rc.10"
    assert max_satisfying(rcs + ["2.0.0"], "^2.0.0-rc.10") == "2.0.0"


@pytest.mark.parametrize(
    "spec, version, expected",
    [
        (">=1.0.0-rc.2", "1.0.0-rc.10", True),
        ("<1.0.0-rc.10", "1.0.0-rc.9", True),
        ("<1.0.0-rc.10", "1.0.0-rc.100", False),
        ("^1.2.3-beta.2", "1.2.3-beta.10", True),
        ("^1.2.3-beta.10", "1.2.3-beta.9", False),
        ("~1.2.3-beta.2", "1.2.3-beta.11", True),
        (">1.0.0-alpha.9", "1.0.0-alpha.-", True),
        ("<1.0.0-a.-x", "1.0.0-a.9", True),
        (">=1.0.0-alpha.1 <1.0.0-alpha.beta", "1.0.0-alpha.20", True),
        ("1.0.0-rc.2 - 1.0.0-rc.10", "1.0.0-rc.3", True),
        ("1.0.0-rc.2 - 1.0.0-rc.10", "1.0.0-rc.11", False),
        ("^1.0.0", "1.1.0-rc.10", False),
    ],
)
def test_range_tests(spec, version, expected):
    assert Range.parse(spec).satisfied_by(version) is expected


def test_resolver_pins_latest_prerelease():
    index = {"engine": ["4.0.0-beta.2", "4.0.0-beta.9", "4.0.0-beta.10", "3.9.0"],
             "ui": ["1.0.0-1", "1.0.0-2", "1.0.0-10"]}
    assert resolve(index, {"engine": "^4.0.0-beta.1", "ui": ">=1.0.0-1 <1.0.0"}) == {
        "engine": "4.0.0-beta.10", "ui": "1.0.0-10"}
    assert resolve({"x": ["1.0.0-rc.9", "1.0.0-rc.10"]}, {"x": "*"}, include_prerelease=True) == {"x": "1.0.0-rc.10"}


def test_release_ordering_unchanged():
    assert sort_versions(["1.10.0", "1.2.0", "1.2.10", "1.2.9"]) == ["1.2.0", "1.2.9", "1.2.10", "1.10.0"]
    assert Version.parse("1.0.0-rc.99") < Version.parse("1.0.0") < Version.parse("1.0.1-0")
