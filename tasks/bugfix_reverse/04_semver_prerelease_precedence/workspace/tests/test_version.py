import pytest

from pinpoint import InvalidVersion, Version


@pytest.mark.parametrize("text", ["1.2.3", "0.0.0", "1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-0.3.7",
                                  "1.0.0-x.7.z.92", "1.0.0+20130313144700", "1.0.0-beta+exp.sha.5114f85",
                                  "1.0.0-x-y-z.--", "v2.0.0"])
def test_parse_valid(text):
    assert str(Version.parse(text)) == text.lstrip("v")


@pytest.mark.parametrize("text", ["1.2", "01.2.3", "1.2.3-01", "1.2.3-", "1.2.3+", "1.2.3-a..b", "a.b.c"])
def test_parse_invalid(text):
    with pytest.raises(InvalidVersion):
        Version.parse(text)


def test_release_ordering():
    vs = ["1.10.0", "1.2.0", "1.2.10", "1.2.9", "0.9.9", "2.0.0"]
    assert [str(v) for v in sorted(map(Version.parse, vs))] == ["0.9.9", "1.2.0", "1.2.9", "1.2.10", "1.10.0", "2.0.0"]


def test_prerelease_before_release():
    assert Version.parse("1.0.0-rc.1") < Version.parse("1.0.0")
    assert Version.parse("1.0.0") < Version.parse("1.0.1-alpha")


def test_simple_prerelease_ordering():
    assert Version.parse("1.0.0-alpha") < Version.parse("1.0.0-alpha.1")
    assert Version.parse("1.0.0-alpha") < Version.parse("1.0.0-beta")
    assert Version.parse("1.0.0-beta") < Version.parse("1.0.0-rc")


def test_build_metadata_ignored_for_precedence():
    a, b = Version.parse("1.0.0+a"), Version.parse("1.0.0+b")
    assert a == b and hash(a) == hash(b) and not a < b


def test_bump():
    v = Version.parse("1.2.3-rc.1")
    assert (str(v.bump("major")), str(v.bump("minor")), str(v.bump("patch"))) == ("2.0.0", "1.3.0", "1.2.4")
