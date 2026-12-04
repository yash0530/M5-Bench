import pytest

from hookguard import MalformedHeaderError, parse_signature_header


def test_parse_valid_header():
    sig = "a" * 64
    parsed = parse_signature_header(f"t=1700000000,v1={sig}")
    assert parsed.timestamp == 1700000000
    assert parsed.signatures == (sig,)


def test_parse_rejects_missing_fields():
    with pytest.raises(MalformedHeaderError):
        parse_signature_header("v1=" + "a" * 64)
    with pytest.raises(MalformedHeaderError):
        parse_signature_header("t=1700000000")
    with pytest.raises(MalformedHeaderError):
        parse_signature_header("")
