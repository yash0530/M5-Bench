# jwtguard — Hardened HMAC JWT Verifier & Key Loader

You are working in the `jwtguard` repository (current directory): a Python 3.12
stdlib-only library for HMAC-SHA JWT verification and directory-backed key
lookup.

## Problem & Security Findings

The current implementation in `src/jwtguard/verifier.py` passes basic smoke
tests on valid `HS256` tokens, but fails security audit checks across five
vulnerability classes:

1. **`alg=none` bypass**: Tokens claiming `alg="none"` (or case variants such as
   `"None"`) are accepted without verifying a signature.
2. **Algorithm confusion**: Public asymmetric keys (e.g., `key_type != "hmac"` or
   PEM-encoded public keys) and mismatched `KeyRecord.alg` pins can be misused
   as HMAC secrets, and inline key headers (`jwk`, `jku`, `x5u`, `x5c`) or
   disallowed `allowed_algs` are not strictly enforced.
3. **`kid` path traversal**: `load_key_from_dir()` constructs paths directly from
   the untrusted `kid` header without strict character allowlisting, canonical
   containment checks, or symlink rejection.
4. **Non-constant-time signature comparison**: Signature verification compares
   values using `==` instead of `hmac.compare_digest()` on raw digest bytes.
5. **Temporal claim & clock-skew bypass**: `nbf` and `iat` are ignored, `exp` is
   not required when `require_exp=True`, `now == exp` is not rejected, non-finite
   or boolean timestamps (`bool`, `NaN`, `Infinity`) slip through, and an
   excessive/attacker-influenced clock-skew window bypasses expiration.

Read `README.md` for the full specification of `KeyRecord`, `load_key_from_dir`,
`sign_hs_token`, `verify_token`, and the exception hierarchy.

## What to do

1. Fix `src/jwtguard/verifier.py` (using Python 3.12 stdlib only) to remediate
   all five vulnerability classes while preserving valid token handling.
2. Add a regression test file under `tests/` that **fails on the initial code
   and passes with your fix**, exercising the public API (`jwtguard`) only.

## Constraints

- Do not modify `pyproject.toml` or `README.md`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
