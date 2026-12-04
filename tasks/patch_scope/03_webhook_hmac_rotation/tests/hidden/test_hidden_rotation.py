"""Hidden contract tests for HG-209 (never shipped to the agent)."""
from __future__ import annotations

import inspect
import time

import pytest

from hookguard import (
    MalformedHeaderError,
    SignatureMismatchError,
    TimestampExpiredError,
    WebhookSigner,
    WebhookVerifier,
    parse_signature_header,
)
import hookguard.verifier as verifier_mod


def test_init_signature_preserved_and_extended():
    params = inspect.signature(WebhookVerifier.__init__).parameters
    assert list(params) == ["self", "secret", "tolerance", "clock", "previous_secrets"]
    assert params["secret"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    for name in ("tolerance", "clock", "previous_secrets"):
        assert params[name].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["tolerance"].default == 300
    assert params["clock"].default is time.time
    assert params["previous_secrets"].default == ()


@pytest.mark.parametrize("bad_tol", [-1, True, False, 1.5])
def test_tolerance_validation(bad_tol):
    with pytest.raises(ValueError):
        WebhookVerifier("sec", tolerance=bad_tol)


def test_empty_secret_or_previous_secret_rejected():
    with pytest.raises(ValueError):
        WebhookVerifier("")
    with pytest.raises(ValueError):
        WebhookVerifier("primary", previous_secrets=["ok", ""])
    with pytest.raises(ValueError):
        WebhookVerifier("primary", previous_secrets=[b""])


def test_parser_multiple_v1_uppercase_hex_and_unknown_schemes():
    sig1 = "A" * 64
    sig2 = "0123456789abcdef" * 4
    hdr = f" v0=legacy , t=1700000000 , v1={sig1} , v2=future_sig , v1={sig2} "
    parsed = parse_signature_header(hdr)
    assert parsed.timestamp == 1700000000
    assert parsed.signatures == (sig1.lower(), sig2)


@pytest.mark.parametrize(
    "bad_header",
    [
        "t=-1,v1=" + "a" * 64,
        "t=+10,v1=" + "a" * 64,
        "t=10,t=10,v1=" + "a" * 64,
        "t=10,,v1=" + "a" * 64,
        "t=10,v1=" + "a" * 63,
        "t=10,v1=" + "z" * 64,
        "t=10,v0=" + "a" * 64,
        "t=10,garbage",
    ],
)
def test_parser_rejects_malformed_headers(bad_header):
    with pytest.raises(MalformedHeaderError):
        parse_signature_header(bad_header)


def test_rotation_accepts_primary_or_previous_secrets_and_multi_v1_headers():
    now = 1_700_000_500
    old_signer = WebhookSigner("old_key", clock=lambda: float(now))
    new_signer = WebhookSigner("new_key", clock=lambda: float(now))
    verifier = WebhookVerifier(
        "new_key",
        previous_secrets=["older_key", "old_key"],
        tolerance=300,
        clock=lambda: float(now + 5),
    )
    payload = '{"id":"evt_1"}'

    assert verifier.verify(payload, new_signer.sign(payload)) == now
    assert verifier.verify(payload, old_signer.sign(payload)) == now

    # Sender emitting both old and new v1 signatures; verifier only knows old_key or new_key
    dual_hdr = new_signer.sign_many(payload, ["other_key", "old_key"])
    assert verifier.verify(payload, dual_hdr) == now

    only_old_verifier = WebhookVerifier("old_key", tolerance=300, clock=lambda: float(now))
    assert only_old_verifier.verify(payload, dual_hdr) == now


def test_future_timestamp_outside_tolerance_is_rejected():
    now = 1_700_000_000
    signer = WebhookSigner("k1", clock=lambda: float(now + 301))
    verifier = WebhookVerifier("k1", tolerance=300, clock=lambda: float(now))
    hdr = signer.sign(b"hello")
    with pytest.raises(TimestampExpiredError):
        verifier.verify(b"hello", hdr)


def test_zero_tolerance_and_none_tolerance():
    now = 1_700_000_000
    signer = WebhookSigner("k1", clock=lambda: float(now))
    hdr = signer.sign(b"hi")

    strict = WebhookVerifier("k1", tolerance=0, clock=lambda: float(now))
    assert strict.verify(b"hi", hdr) == now
    with pytest.raises(TimestampExpiredError):
        WebhookVerifier("k1", tolerance=0, clock=lambda: float(now + 1)).verify(b"hi", hdr)

    no_limit = WebhookVerifier("k1", tolerance=None, clock=lambda: float(now + 999999))
    assert no_limit.verify(b"hi", hdr) == now


def test_no_early_short_circuit_across_secrets_or_signatures(monkeypatch):
    now = 1_700_000_000
    s1 = WebhookSigner("k1", clock=lambda: float(now))
    hdr = s1.sign_many(b"data", ["k2", "k3"])  # 3 v1 signatures

    calls = 0
    orig = verifier_mod.constant_time_compare

    def counting_compare(a: str, b: str) -> bool:
        nonlocal calls
        calls += 1
        return orig(a, b)

    monkeypatch.setattr(verifier_mod, "constant_time_compare", counting_compare)
    verifier = WebhookVerifier("k1", previous_secrets=["k2"], clock=lambda: float(now))
    assert verifier.verify(b"data", hdr) == now
    # 2 active secrets * 3 v1 signatures = 6 comparisons (even though first pair matches!)
    assert calls == 6


def test_wrong_secrets_still_raise_signature_mismatch():
    now = 1_700_000_000
    hdr = WebhookSigner("unknown", clock=lambda: float(now)).sign("body")
    verifier = WebhookVerifier("k1", previous_secrets=["k2"], clock=lambda: float(now))
    with pytest.raises(SignatureMismatchError):
        verifier.verify("body", hdr)
