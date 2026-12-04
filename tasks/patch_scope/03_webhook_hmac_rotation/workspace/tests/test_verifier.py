import pytest

from hookguard import (
    SignatureMismatchError,
    TimestampExpiredError,
    WebhookSigner,
    WebhookVerifier,
)


def test_sign_and_verify_round_trip():
    now = 1_700_000_100
    signer = WebhookSigner("whsec_live", clock=lambda: float(now))
    verifier = WebhookVerifier("whsec_live", tolerance=300, clock=lambda: float(now + 10))
    hdr = signer.sign('{"event":"invoice.paid"}')
    assert verifier.verify('{"event":"invoice.paid"}', hdr) == now


def test_rejects_expired_and_tampered():
    now = 1_700_000_000
    signer = WebhookSigner("whsec_live", clock=lambda: float(now))
    hdr = signer.sign(b"payload")

    verifier = WebhookVerifier("whsec_live", tolerance=60, clock=lambda: float(now + 61))
    with pytest.raises(TimestampExpiredError):
        verifier.verify(b"payload", hdr)

    fresh = WebhookVerifier("whsec_live", tolerance=60, clock=lambda: float(now))
    with pytest.raises(SignatureMismatchError):
        fresh.verify(b"tampered", hdr)
