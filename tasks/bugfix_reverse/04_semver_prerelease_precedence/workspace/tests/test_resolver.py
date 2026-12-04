import pytest

from pinpoint import ResolutionError, max_satisfying, resolve, sort_versions

INDEX = {
    "http-core": ["1.0.0", "1.1.0", "1.2.0", "1.2.1", "2.0.0-beta", "2.0.0"],
    "json-fast": ["0.1.0", "0.1.4", "0.2.0", "not-a-version"],
    "metrics": ["3.0.0-alpha", "3.0.0-beta", "3.0.0-rc"],
}


def test_max_satisfying():
    assert max_satisfying(INDEX["http-core"], "^1.0.0") == "1.2.1"
    assert max_satisfying(INDEX["http-core"], ">=2.0.0-beta") == "2.0.0"
    assert max_satisfying(INDEX["json-fast"], "^0.1.0") == "0.1.4"
    assert max_satisfying(INDEX["http-core"], "^3.0.0") is None


def test_prerelease_only_when_asked():
    assert max_satisfying(INDEX["metrics"], "^3.0.0-alpha") == "3.0.0-rc"
    assert max_satisfying(INDEX["metrics"], "*") is None
    assert max_satisfying(INDEX["metrics"], "*", include_prerelease=True) == "3.0.0-rc"


def test_resolve():
    assert resolve(INDEX, {"http-core": "~1.2", "json-fast": "0.2.x"}) == {"http-core": "1.2.1", "json-fast": "0.2.0"}
    with pytest.raises(ResolutionError):
        resolve(INDEX, {"http-core": ">=9"})
    with pytest.raises(ResolutionError):
        resolve(INDEX, {"nope": "*"})


def test_sort_versions():
    assert sort_versions(["1.0.0", "1.0.0-beta", "0.9.0", "1.0.0-alpha"]) == ["0.9.0", "1.0.0-alpha", "1.0.0-beta", "1.0.0"]
    assert sort_versions(["1.0.0", "2.0.0"], reverse=True) == ["2.0.0", "1.0.0"]
