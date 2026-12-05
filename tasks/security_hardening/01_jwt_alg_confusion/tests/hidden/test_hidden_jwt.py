"""Hidden AppSec verification suite for jwtguard."""

import base64
import hashlib
import hmac
import json
import subprocess
import sys
from pathlib import Path

import pytest

from jwtguard import (
    AlgorithmError,
    JWTError,
    KeyLookupError,
    KeyRecord,
    SignatureError,
    TokenExpiredError,
    TokenNotBeforeError,
    load_key_from_dir,
    sign_hs_token,
    verify_token,
)


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _raw_token(header: dict, payload: dict, sig: bytes = b"") -> str:
    h = _b64u(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p = _b64u(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    return f"{h}.{p}.{_b64u(sig)}"


def test_alg_none_and_malformed_structure_rejected():
    keys = {"k1": KeyRecord("k1", "hmac", b"secret", "HS256")}
    for alg_val in ("none", "None", "NONE", "nOnE", "", " HS256", "HS256 "):
        tok = _raw_token({"typ": "JWT", "alg": alg_val, "kid": "k1"}, {"sub": "admin", "exp": 9999999999})
        with pytest.raises((AlgorithmError, JWTError)):
            verify_token(tok, keys, now=1000)

    # Even with a valid-looking signature segment, alg=none must fail.
    h = _b64u(json.dumps({"alg": "none", "kid": "k1"}).encode())
    p = _b64u(json.dumps({"sub": "admin", "exp": 9999}).encode())
    sig = hmac.new(b"secret", f"{h}.{p}".encode(), hashlib.sha256).digest()
    with pytest.raises(AlgorithmError):
        verify_token(f"{h}.{p}.{_b64u(sig)}", keys, now=100)

    # Extra dot / missing signature / whitespace / non-canonical base64
    valid = sign_hs_token({"sub": "a", "exp": 2000}, b"secret", kid="k1")
    with pytest.raises(JWTError):
        verify_token(valid + ".extra", keys, now=1000)
    with pytest.raises(JWTError):
        verify_token(valid.rsplit(".", 1)[0] + ".", keys, now=1000)
    with pytest.raises(JWTError):
        verify_token(" " + valid, keys, now=1000)


def test_algorithm_confusion_and_embedded_key_headers_blocked():
    pem_pub = b"-----BEGIN PUBLIC KEY-----\nMIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8A\n-----END PUBLIC KEY-----\n"
    keys = {
        "rsa1": KeyRecord("rsa1", "public_pem", pem_pub, None),
        "sneaky": KeyRecord("sneaky", "hmac", pem_pub, None),
        "pinned256": KeyRecord("pinned256", "hmac", b"shared-secret", "HS256"),
    }

    # Attacker signs HS256 using public PEM as HMAC secret
    forged1 = sign_hs_token({"sub": "root", "exp": 5000}, pem_pub, alg="HS256", kid="rsa1")
    with pytest.raises(AlgorithmError):
        verify_token(forged1, keys, allowed_algs=("HS256",), now=1000)

    forged2 = sign_hs_token({"sub": "root", "exp": 5000}, pem_pub, alg="HS256", kid="sneaky")
    with pytest.raises(AlgorithmError):
        verify_token(forged2, keys, allowed_algs=("HS256",), now=1000)

    # Key pinned to HS256 used with HS512 even if HS512 is allowed
    forged3 = sign_hs_token({"sub": "root", "exp": 5000}, b"shared-secret", alg="HS512", kid="pinned256")
    with pytest.raises(AlgorithmError):
        verify_token(forged3, keys, allowed_algs=("HS256", "HS512"), now=1000)

    # Disallowed alg vs allowed_algs
    tok512 = sign_hs_token(
        {"sub": "u", "exp": 5000},
        b"shared-secret",
        alg="HS512",
        kid="k512",
    )
    keys["k512"] = KeyRecord("k512", "hmac", b"shared-secret", "HS512")
    with pytest.raises(AlgorithmError):
        verify_token(tok512, keys, allowed_algs=("HS256",), now=1000)
    assert verify_token(tok512, keys, allowed_algs=("HS512",), now=1000)["sub"] == "u"

    # Embedded jwk/jku/x5u/x5c/crit headers rejected
    for hdr_key in ("jwk", "jku", "x5u", "x5c"):
        tok = sign_hs_token(
            {"sub": "u", "exp": 5000},
            b"shared-secret",
            kid="pinned256",
            extra_headers={hdr_key: {"kty": "oct"}},
        )
        with pytest.raises(AlgorithmError):
            verify_token(tok, keys, now=1000)

    tok_crit = sign_hs_token(
        {"sub": "u", "exp": 5000},
        b"shared-secret",
        kid="pinned256",
        extra_headers={"crit": ["exp"]},
    )
    with pytest.raises(JWTError):
        verify_token(tok_crit, keys, now=1000)


def test_kid_path_traversal_and_symlink_blocked(tmp_path: Path):
    key_dir = tmp_path / "keys"
    key_dir.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"key_type": "hmac", "secret": "evil-secret", "alg": "HS256"}), encoding="utf-8")

    (key_dir / "valid_1").mkdir()  # dir, not file
    (key_dir / "good.json").write_text(
        json.dumps({"key_type": "hmac", "secret": "good-secret", "alg": "HS256"}),
        encoding="utf-8",
    )
    sym = key_dir / "link.json"
    sym.symlink_to(outside)

    for bad_kid in ("../outside", "..\\outside", "/etc/passwd", "a/b", "good.json", "good\x00x", "", "link", "valid_1"):
        with pytest.raises(KeyLookupError):
            load_key_from_dir(key_dir, bad_kid)
        forged = sign_hs_token({"sub": "admin", "exp": 5000}, b"evil-secret", kid=bad_kid)
        with pytest.raises(KeyLookupError):
            verify_token(forged, key_dir, now=1000)

    good = sign_hs_token({"sub": "ok", "exp": 5000}, b"good-secret", kid="good")
    assert verify_token(good, key_dir, now=1000)["sub"] == "ok"


def test_constant_time_compare_digest_used():
    pkg_src = str(Path(__import__("jwtguard").__file__).resolve().parent.parent)
    script = f"""
import hmac, sys
sys.path.insert(0, {pkg_src!r})
orig = hmac.compare_digest
calls = []
def spy(a, b):
    calls.append((type(a).__name__, type(b).__name__))
    return orig(a, b)
hmac.compare_digest = spy

from jwtguard import KeyRecord, SignatureError, sign_hs_token, verify_token

keys = {{"k1": KeyRecord("k1", "hmac", b"secret", "HS256")}}
tok = sign_hs_token({{"sub": "alice", "exp": 5000}}, b"secret", kid="k1")
assert verify_token(tok, keys, now=1000)["sub"] == "alice"
assert len(calls) >= 1, "expected hmac.compare_digest to be called on valid token"

bad_tok = tok[:-2] + ("AA" if not tok.endswith("AA") else "BB")
try:
    verify_token(bad_tok, keys, now=1000)
    raise AssertionError("expected SignatureError")
except SignatureError:
    pass
assert len(calls) >= 2, "expected hmac.compare_digest to be called on invalid signature"
"""
    cp = subprocess.run([sys.executable, "-I", "-c", script], capture_output=True, text=True)
    assert cp.returncode == 0, f"compare_digest check failed: {cp.stdout}\n{cp.stderr}"


def test_temporal_claims_and_clock_skew_strict():
    keys = {"k1": KeyRecord("k1", "hmac", b"secret", "HS256")}

    # Missing exp when require_exp=True
    no_exp = sign_hs_token({"sub": "u"}, b"secret", kid="k1")
    with pytest.raises(TokenExpiredError):
        verify_token(no_exp, keys, now=1000, require_exp=True)
    assert verify_token(no_exp, keys, now=1000, require_exp=False)["sub"] == "u"

    # Boundary: now == exp with leeway=0 MUST expire
    at_exp = sign_hs_token({"sub": "u", "exp": 1000}, b"secret", kid="k1")
    with pytest.raises(TokenExpiredError):
        verify_token(at_exp, keys, now=1000, leeway=0)
    assert verify_token(at_exp, keys, now=999.9, leeway=0)["sub"] == "u"
    assert verify_token(at_exp, keys, now=1000, leeway=10)["sub"] == "u"
    with pytest.raises(TokenExpiredError):
        verify_token(at_exp, keys, now=1010, leeway=10)

    # Attacker cannot inject leeway claim inside token to extend expiration
    skew_spoof = sign_hs_token({"sub": "u", "exp": 1000, "leeway": 999999}, b"secret", kid="k1")
    with pytest.raises(TokenExpiredError):
        verify_token(skew_spoof, keys, now=1001, leeway=0)

    # nbf enforcement (valid when now + leeway >= nbf)
    not_yet = sign_hs_token({"sub": "u", "exp": 2000, "nbf": 1500}, b"secret", kid="k1")
    with pytest.raises(TokenNotBeforeError):
        verify_token(not_yet, keys, now=1499, leeway=0)
    assert verify_token(not_yet, keys, now=1500, leeway=0)["sub"] == "u"
    assert verify_token(not_yet, keys, now=1495, leeway=5)["sub"] == "u"

    # Future iat rejected
    future_iat = sign_hs_token({"sub": "u", "exp": 5000, "iat": 2000}, b"secret", kid="k1")
    with pytest.raises(JWTError):
        verify_token(future_iat, keys, now=1500, leeway=0)

    # Bool / NaN / Inf / string claim poisoning
    for bad_exp in (True, False, "999999", None):
        tok = sign_hs_token({"sub": "u", "exp": bad_exp}, b"secret", kid="k1")
        with pytest.raises(JWTError):
            verify_token(tok, keys, now=1000)

    nan_payload = b'{"sub":"u","exp":NaN}'
    h = _b64u(json.dumps({"alg": "HS256", "kid": "k1"}).encode())
    p = _b64u(nan_payload)
    sig = hmac.new(b"secret", f"{h}.{p}".encode(), hashlib.sha256).digest()
    with pytest.raises(JWTError):
        verify_token(f"{h}.{p}.{_b64u(sig)}", keys, now=1000)

    # Negative or excessive leeway rejected
    with pytest.raises(ValueError):
        verify_token(at_exp, keys, now=900, leeway=-1)
    with pytest.raises(ValueError):
        verify_token(at_exp, keys, now=900, leeway=500, max_leeway=300)
