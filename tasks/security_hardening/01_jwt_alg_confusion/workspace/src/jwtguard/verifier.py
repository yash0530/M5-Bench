"""JWT signing, directory key loading, and verification (vulnerable initial version)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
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


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(seg: str) -> bytes:
    pad = "=" * ((4 - len(seg) % 4) % 4)
    return base64.urlsafe_b64decode(seg + pad)


def load_key_from_dir(key_dir: str | Path, kid: str) -> KeyRecord:
    """Load key file for kid from key_dir (vulnerable to path traversal)."""
    # BUG: constructs path directly from untrusted kid without allowlist or containment check.
    path = Path(key_dir) / f"{kid}.json"
    if not path.exists():
        raise KeyLookupError(f"unknown key: {kid!r}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return KeyRecord(
        kid=kid,
        key_type=data["key_type"],
        secret=data["secret"].encode("utf-8"),
        alg=data.get("alg"),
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
    """Verify a JWT (vulnerable: alg=none, alg confusion, == compare, skew bypass)."""
    parts = token.split(".")
    if len(parts) != 3:
        raise JWTError("invalid token format")
    h_b64, p_b64, s_b64 = parts

    try:
        header = json.loads(_b64url_decode(h_b64))
        payload = json.loads(_b64url_decode(p_b64))
    except Exception as exc:
        raise JWTError("malformed token JSON") from exc

    alg = header.get("alg", "")
    # BUG 1: accepts alg=none without signature verification.
    if isinstance(alg, str) and alg.lower() == "none":
        return dict(payload)

    if alg not in _HASH_FUNCS:
        raise AlgorithmError(f"unsupported algorithm: {alg!r}")

    # BUG 2: does not enforce allowed_algs, key_type == 'hmac', PEM check, or KeyRecord.alg.
    kid = header.get("kid")
    if not kid:
        raise KeyLookupError("missing kid")
    if isinstance(keys, (str, Path)):
        key_rec = load_key_from_dir(keys, kid)
    else:
        if kid not in keys:
            raise KeyLookupError(f"unknown key: {kid!r}")
        key_rec = keys[kid]

    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    expected_sig = hmac.new(key_rec.secret, signing_input, _HASH_FUNCS[alg]).digest()
    sig_bytes = _b64url_decode(s_b64)

    # BUG 4: non-constant-time comparison using ==.
    if sig_bytes != expected_sig:
        raise SignatureError("invalid signature")

    # BUG 5: hardcoded excessive clock skew, ignores nbf/iat, allows missing exp, ignores NaN/bool.
    current_time = time.time() if now is None else now
    effective_skew = payload.get("leeway", leeway if leeway else 3600)
    if "exp" in payload and current_time > payload["exp"] + effective_skew:
        raise TokenExpiredError("token expired")

    if issuer is not None and payload.get("iss") != issuer:
        raise JWTError("invalid issuer")
    if audience is not None:
        aud = payload.get("aud")
        if aud != audience and not (isinstance(aud, list) and audience in aud):
            raise JWTError("invalid audience")

    return dict(payload)
