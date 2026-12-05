# jwtguard

Hardened Python 3.12 stdlib-only HMAC-SHA JWT verifier and key directory loader.

## Exceptions

All verification and key lookup errors inherit from `JWTError(ValueError)`:

- `AlgorithmError(JWTError)`
- `KeyLookupError(JWTError)`
- `SignatureError(JWTError)`
- `TokenExpiredError(JWTError)`
- `TokenNotBeforeError(JWTError)`

## Data Model

`KeyRecord(kid: str, key_type: str, secret: bytes, alg: str | None = None)`

- `key_type == "hmac"` indicates a symmetric HMAC key. Any other `key_type`
  (e.g., `"public_pem"`, `"rsa_public"`, `"ec_public"`) or any secret whose
  bytes contain a PEM block header (`-----BEGIN `) MUST NOT be used for HMAC.
- If `alg` is not `None`, the token header's `alg` MUST exactly equal `alg`.

## Public API

### `load_key_from_dir(key_dir: str | Path, kid: str) -> KeyRecord`

Loads `<kid>.json` from `key_dir`.

- `kid` MUST be a `str` matching `^[A-Za-z0-9_-]{1,64}$`. Otherwise raise
  `KeyLookupError`.
- The resolved path MUST NOT be a symlink, MUST remain strictly inside
  `Path(key_dir).resolve()`, and MUST be an existing regular file. Otherwise
  raise `KeyLookupError`.
- The JSON file must be an object containing string `"key_type"` and `"secret"`,
  and optional `"alg"` (`str | None`). Invalid JSON or missing/invalid fields
  raise `KeyLookupError`.

### `sign_hs_token(payload: dict[str, Any], secret: bytes, *, alg: str = "HS256", kid: str | None = None, extra_headers: dict[str, Any] | None = None) -> str`

Signs a compact JWT using `"HS256"`, `"HS384"`, or `"HS512"` with unpadded
base64url segments. Raises `AlgorithmError` for unsupported `alg`.

### `verify_token(token: str, keys: Mapping[str, KeyRecord] | str | Path, *, allowed_algs: Iterable[str] = ("HS256",), now: float | None = None, leeway: float = 0.0, require_exp: bool = True, max_leeway: float = 300.0, issuer: str | None = None, audience: str | None = None) -> dict[str, Any]`

1. **Parameter validation**:
   - `max_leeway` and `leeway` must be finite `int | float` (never `bool`), with
     `0 <= leeway <= max_leeway` and `max_leeway >= 0`; otherwise raise `ValueError`.
   - `now`, if provided, must be a finite `int | float` (never `bool`);
     otherwise raise `ValueError`.
2. **Structure & JSON parsing**:
   - Token must be a `str` with no whitespace or control characters and split on
     `"."` into exactly 3 non-empty segments matching `^[A-Za-z0-9_-]+$`.
   - Header and payload segments must decode strictly as canonical unpadded
     base64url (re-encoding the decoded bytes matches the segment), valid UTF-8,
     and JSON objects (`dict`) without `NaN`/`Infinity`/`-Infinity` constants or
     duplicate keys. Otherwise raise `JWTError`.
3. **Header & algorithm enforcement**:
   - `alg` must be a `str` in `{"HS256", "HS384", "HS512"}` AND in
     `allowed_algs` (exact case-sensitive match). `"none"` / `"None"` /
     unknown / unallowed algorithms raise `AlgorithmError`.
   - Reject headers containing `"jwk"`, `"jku"`, `"x5u"`, or `"x5c"` with
     `AlgorithmError`.
   - Reject headers containing `"crit"` with `JWTError`.
4. **Key lookup & algorithm-key binding**:
   - `kid` in header must be a `str` matching `^[A-Za-z0-9_-]{1,64}$` (else
     `KeyLookupError`).
   - Load `KeyRecord` from `keys` (using `load_key_from_dir` when `keys` is a
     `str | Path`, or mapping lookup when `keys` is a `Mapping`). Missing keys
     or empty `secret` raise `KeyLookupError`.
   - Require `key_record.key_type == "hmac"` and ensure `key_record.secret` does
     not contain a PEM header (`-----BEGIN `); if `key_record.alg is not None`,
     require `key_record.alg == alg`. Violations raise `AlgorithmError`.
5. **Constant-time signature check**:
   - Compute expected HMAC digest over `f"{header_b64}.{payload_b64}".encode("ascii")`
     and decode the signature segment canonically.
   - Compare raw digest bytes using `hmac.compare_digest(sig_bytes, expected_sig)`
     (and check exact digest length). Mismatch raises `SignatureError`.
6. **Claims validation**:
   - Token claims/headers MUST NEVER override caller `leeway`.
   - `exp`: required when `require_exp=True` (raise `TokenExpiredError` if
     missing). If present, must be finite `int | float` (not `bool`, else
     `JWTError`). Reject when `current_time >= exp + leeway` (`TokenExpiredError`).
   - `nbf`: if present, must be finite `int | float` (not `bool`, else
     `JWTError`). Reject when `current_time + leeway < nbf` (`TokenNotBeforeError`).
   - `iat`: if present, must be finite `int | float` (not `bool`, else
     `JWTError`). Reject when `iat > current_time + leeway` (`JWTError`).
   - `issuer`: if provided, require `payload.get("iss") == issuer` (`JWTError`).
   - `audience`: if provided, require `payload.get("aud") == audience` or
     `audience in payload.get("aud")` when `aud` is a `list[str]` (`JWTError`).
