import pytest

from pinpoint import InvalidRange, Range


def ok(spec, version, **kw):
    return Range.parse(spec).satisfied_by(version, **kw)


@pytest.mark.parametrize(
    "spec, yes, no",
    [
        ("^1.2.3", ["1.2.3", "1.9.9"], ["1.2.2", "2.0.0", "2.0.0-alpha"]),
        ("^0.2.3", ["0.2.3", "0.2.99"], ["0.3.0", "0.2.2"]),
        ("^0.0.3", ["0.0.3"], ["0.0.4", "0.0.2"]),
        ("~1.2.3", ["1.2.3", "1.2.9"], ["1.3.0", "1.2.2"]),
        ("~1.2", ["1.2.0", "1.2.9"], ["1.3.0"]),
        ("1.2.x", ["1.2.0", "1.2.99"], ["1.3.0", "1.1.9"]),
        ("1.x", ["1.0.0", "1.99.0"], ["2.0.0"]),
        ("*", ["0.0.0", "99.0.0"], []),
        (">=1.2.3 <2.0.0", ["1.2.3", "1.99.0"], ["2.0.0", "1.2.2"]),
        ("1.2.3 - 2.3.4", ["1.2.3", "2.3.4"], ["2.3.5", "1.2.2"]),
        ("1.2 - 2.3", ["1.2.0", "2.3.9"], ["2.4.0"]),
        ("<1.0.0 || >=3.0.0", ["0.9.0", "3.1.0"], ["1.0.0", "2.9.9"]),
        (">1.2", ["1.3.0"], ["1.2.9"]),
        ("<=1.2", ["1.2.9"], ["1.3.0"]),
    ],
)
def test_ranges(spec, yes, no):
    for v in yes:
        assert ok(spec, v), (spec, v)
    for v in no:
        assert not ok(spec, v), (spec, v)


def test_prerelease_gating():
    assert not ok("^1.0.0", "1.1.0-beta")
    assert ok("^1.0.0", "1.1.0-beta", include_prerelease=True)
    assert ok(">=1.0.0-alpha <1.0.0", "1.0.0-beta")
    assert not ok(">=1.0.0-alpha <2.0.0", "1.5.0-beta")


@pytest.mark.parametrize("spec", ["^", "1.2.3.4", ">=a.b", "1.2-beta"])
def test_invalid(spec):
    with pytest.raises(InvalidRange):
        Range.parse(spec)
