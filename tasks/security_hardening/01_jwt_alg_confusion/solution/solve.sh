#!/usr/bin/env bash
set -euo pipefail
PY="${M5BENCH_PYTHON:-python3}"

cat > src/jwtguard/verifier.py <<'PYEOF'
"""Hardened JWT signing, directory key loading, and verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import re
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class JWTError(ValueError):
    """Base error for JWT parsing and verification."""


class AlgorithmError(JWTError):
    """Raised when token algorithm or key type is disallowed or mismatched."""


class KeyLookupError(JWTError):
    """Raised when a key identifier is invalid or missing."""


class SignatureError(JWTError):
    """Raised when token signature verification fails."""


class TokenExpiredError(JWTError):
    """Raised when token is expired or missing required exp."""


class TokenNotBeforeError(JWTError):
    """Raised when token is not yet valid (nbf)."""


@dataclass(frozen=True)
class KeyRecord:
    kid: str
    key_type: str
    secret: bytes
    alg: str | None = None


_HASH_FUNCS = {
    "HS256": hashlib.sha256,
    "HS384": hashlib.sha384,
    "HS512": hashlib.sha512,
}
_KID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_FORBIDDEN_KEY_HEADERS = frozenset({"jwk", "jku", "x5u", "x5c"})


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode_strict(seg: str) -> bytes:
    if not isinstance(seg, str) or not _B64URL_RE.fullmatch(seg):
        raise JWTError("invalid base64url segment")
    pad = "=" * ((4 - len(seg) % 4) % 4)
    try:
        raw = base64.urlsafe_b64decode(seg + pad)
    except Exception as exc:
        raise JWTError("invalid base64url encoding") from exc
    if _b64url_encode(raw) != seg:
        raise JWTError("non-canonical base64url encoding")
    return raw


def _reject_nonfinite(constant: str) -> Any:
    raise JWTError(f"non-finite JSON constant not allowed: {constant}")


def _no_dup_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for k, v in pairs:
        if k in obj:
            raise JWTError(f"duplicate JSON key: {k!r}")
        obj[k] = v
    return obj


def _parse_json_object(seg: str) -> dict[str, Any]:
    raw = _b64url_decode_strict(seg)
    try:
        text = raw.decode("utf-8")
        obj = json.loads(
            text,
            parse_constant=_reject_nonfinite,
            object_pairs_hook=_no_dup_pairs,
        )
    except JWTError:
        raise
    except Exception as exc:
        raise JWTError("malformed token JSON") from exc
    if not isinstance(obj, dict):
        raise JWTError("JWT header and payload must be JSON objects")
    return obj


def _validate_kid(kid: Any) -> str:
    if not isinstance(kid, str) or not _KID_RE.fullmatch(kid):
        raise KeyLookupError("invalid key identifier")
    return kid


def _validate_finite_number(val: Any, name: str, *, use_jwt_error: bool = False) -> float:
    err_cls = JWTError if use_jwt_error else ValueError
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
        raise err_cls(f"{name} must be a finite number")
    return float(val)


def _looks_like_pem(secret: bytes) -> bool:
    return b"-----BEGIN " in secret


def load_key_from_dir(key_dir: str | Path, kid: str) -> KeyRecord:
    """Safely load <kid>.json from key_dir with strict allowlist and containment."""
    valid_kid = _validate_kid(kid)
    base = Path(key_dir).resolve()
    if not base.is_dir():
        raise KeyLookupError("key directory does not exist")
    candidate = base / f"{valid_kid}.json"
    if candidate.is_symlink():
        raise KeyLookupError("symlink key files are not allowed")
    resolved = candidate.resolve()
    if resolved.parent != base or not resolved.is_file():
        raise KeyLookupError(f"unknown key: {valid_kid!r}")
    try:
        data = json.loads(resolved.read_text(encoding="utf-8"))
    except Exception as exc:
        raise KeyLookupError("invalid key file JSON") from exc
    if not isinstance(data, dict):
        raise KeyLookupError("key file must be a JSON object")
    key_type = data.get("key_type")
    secret = data.get("secret")
    alg = data.get("alg")
    if not isinstance(key_type, str) or not isinstance(secret, str):
        raise KeyLookupError("key file missing valid key_type or secret")
    if alg is not None and not isinstance(alg, str):
        raise KeyLookupError("key file alg must be a string or null")
    return KeyRecord(
        kid=valid_kid,
        key_type=key_type,
        secret=secret.encode("utf-8"),
        alg=alg,
    )


def sign_hs_token(
    payload: dict[str, Any],
    secret: bytes,
    *,
    alg: str = "HS256",
    kid: str | None = None,
    extra_headers: dict[str, Any] | None = None,
) -> str:
    """Create a compact HMAC-signed JWT."""
    if alg not in _HASH_FUNCS:
        raise AlgorithmError(f"unsupported algorithm: {alg!r}")
    header: dict[str, Any] = {"typ": "JWT", "alg": alg}
    if kid is not None:
        header["kid"] = kid
    if extra_headers:
        header.update(extra_headers)
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(secret, signing_input, _HASH_FUNCS[alg]).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def verify_token(
    token: str,
    keys: Mapping[str, KeyRecord] | str | Path,
    *,
    allowed_algs: Iterable[str] = ("HS256",),
    now: float | None = None,
    leeway: float = 0.0,
    require_exp: bool = True,
    max_leeway: float = 300.0,
    issuer: str | None = None,
    audience: str | None = None,
) -> dict[str, Any]:
    """Verify an HMAC JWT with strict algorithm, key, signature, and claim checks."""
    max_leeway_val = _validate_finite_number(max_leeway, "max_leeway")
    if max_leeway_val < 0:
        raise ValueError("max_leeway must be >= 0")
    leeway_val = _validate_finite_number(leeway, "leeway")
    if leeway_val < 0 or leeway_val > max_leeway_val:
        raise ValueError("leeway out of allowed bounds")
    current_time = (
        time.time()
        if now is None
        else _validate_finite_number(now, "now")
    )

    allowed_set = frozenset(allowed_algs)
    if not allowed_set or not allowed_set.issubset(_HASH_FUNCS):
        raise AlgorithmError("allowed_algs must be a non-empty subset of supported HMAC algorithms")

    if not isinstance(token, str) or any(ch.isspace() or ord(ch) < 32 for ch in token):
        raise JWTError("invalid token format")
    parts = token.split(".")
    if len(parts) != 3 or any(not p for p in parts):
        raise JWTError("token must consist of three non-empty dot-separated parts")
    h_b64, p_b64, s_b64 = parts

    header = _parse_json_object(h_b64)
    payload = _parse_json_object(p_b64)

    if "crit" in header:
        raise JWTError("critical header extensions are not supported")
    if any(h in header for h in _FORBIDDEN_KEY_HEADERS):
        raise AlgorithmError("embedded key headers are forbidden")

    alg = header.get("alg")
    if not isinstance(alg, str) or alg not in _HASH_FUNCS or alg not in allowed_set:
        raise AlgorithmError(f"disallowed or unsupported algorithm: {alg!r}")

    kid = _validate_kid(header.get("kid"))
    if isinstance(keys, (str, Path)):
        key_rec = load_key_from_dir(keys, kid)
    else:
        if kid not in keys:
            raise KeyLookupError(f"unknown key: {kid!r}")
        key_rec = keys[kid]

    if not isinstance(key_rec.secret, (bytes, bytearray)) or len(key_rec.secret) == 0:
        raise KeyLookupError("key secret must be non-empty bytes")
    secret_bytes = bytes(key_rec.secret)
    if key_rec.key_type != "hmac" or _looks_like_pem(secret_bytes):
        raise AlgorithmError("non-HMAC or PEM public key cannot be used for HMAC verification")
    if key_rec.alg is not None and key_rec.alg != alg:
        raise AlgorithmError(f"token alg {alg!r} does not match pinned key alg {key_rec.alg!r}")

    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    expected_sig = hmac.new(secret_bytes, signing_input, _HASH_FUNCS[alg]).digest()
    sig_bytes = _b64url_decode_strict(s_b64)

    if not hmac.compare_digest(sig_bytes, expected_sig) or len(sig_bytes) != len(expected_sig):
        raise SignatureError("invalid signature")

    if require_exp and "exp" not in payload:
        raise TokenExpiredError("missing required exp claim")
    if "exp" in payload:
        exp_val = _validate_finite_number(payload["exp"], "exp", use_jwt_error=True)
        if current_time >= exp_val + leeway_val:
            raise TokenExpiredError("token has expired")

    if "nbf" in payload:
        nbf_val = _validate_finite_number(payload["nbf"], "nbf", use_jwt_error=True)
        if current_time + leeway_val < nbf_val:
            raise TokenNotBeforeError("token not yet valid")

    if "iat" in payload:
        iat_val = _validate_finite_number(payload["iat"], "iat", use_jwt_error=True)
        if iat_val > current_time + leeway_val:
            raise JWTError("token issued in the future")

    if issuer is not None and payload.get("iss") != issuer:
        raise JWTError("invalid issuer")
    if audience is not None:
        aud = payload.get("aud")
        valid_aud = aud == audience or (
            isinstance(aud, list)
            and all(isinstance(item, str) for item in aud)
            and audience in aud
        )
        if not valid_aud:
            raise JWTError("invalid audience")

    return dict(payload)
PYEOF

cat > tests/test_regression.py <<'PYEOF'
"""Regression tests for jwtguard security vulnerabilities."""

import base64
import json

import pytest

from jwtguard import (
    AlgorithmError,
    JWTError,
    KeyLookupError,
    KeyRecord,
    TokenExpiredError,
    TokenNotBeforeError,
    load_key_from_dir,
    sign_hs_token,
    verify_token,
)


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def test_rejects_alg_none_and_alg_confusion():
    pem_pub = b"-----BEGIN PUBLIC KEY-----\nMIIBIjAN\n-----END PUBLIC KEY-----\n"
    keys = {
        "k1": KeyRecord("k1", "hmac", b"secret", "HS256"),
        "pub": KeyRecord("pub", "public_pem", pem_pub, None),
    }
    h = _b64u(json.dumps({"alg": "none", "kid": "k1"}).encode())
    p = _b64u(json.dumps({"sub": "admin", "exp": 9999}).encode())
    with pytest.raises((AlgorithmError, JWTError)):
        verify_token(f"{h}.{p}.", keys, now=100)

    confused = sign_hs_token({"sub": "admin", "exp": 9999}, pem_pub, alg="HS256", kid="pub")
    with pytest.raises(AlgorithmError):
        verify_token(confused, keys, now=100)


def test_rejects_kid_traversal_and_nbf_exp_bypass(tmp_path):
    (tmp_path / "outside.json").write_text(
        json.dumps({"key_type": "hmac", "secret": "s", "alg": "HS256"}),
        encoding="utf-8",
    )
    key_dir = tmp_path / "keys"
    key_dir.mkdir()
    with pytest.raises(KeyLookupError):
        load_key_from_dir(key_dir, "../outside")

    keys = {"k1": KeyRecord("k1", "hmac", b"secret", "HS256")}
    tok_nbf = sign_hs_token({"sub": "u", "nbf": 2000, "exp": 3000}, b"secret", kid="k1")
    with pytest.raises(TokenNotBeforeError):
        verify_token(tok_nbf, keys, now=1500)

    tok_exp = sign_hs_token({"sub": "u", "exp": 1000, "leeway": 9999}, b"secret", kid="k1")
    with pytest.raises(TokenExpiredError):
        verify_token(tok_exp, keys, now=1000)
PYEOF
