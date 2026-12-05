"""Public smoke tests for jwtguard (valid HS256 token verification)."""

import json

from jwtguard import KeyRecord, sign_hs_token, verify_token


def test_valid_hs256_in_memory():
    keys = {"k1": KeyRecord(kid="k1", key_type="hmac", secret=b"super-secret-key", alg="HS256")}
    token = sign_hs_token({"sub": "alice", "exp": 2000, "iss": "auth"}, b"super-secret-key", kid="k1")
    claims = verify_token(token, keys, now=1500, issuer="auth")
    assert claims["sub"] == "alice"


def test_valid_hs256_from_dir(tmp_path):
    (tmp_path / "prod-1.json").write_text(
        json.dumps({"key_type": "hmac", "secret": "dir-secret", "alg": "HS256"}),
        encoding="utf-8",
    )
    token = sign_hs_token({"sub": "bob", "exp": 3000, "aud": "api"}, b"dir-secret", kid="prod-1")
    claims = verify_token(token, tmp_path, now=2500, audience="api")
    assert claims["sub"] == "bob"
