# hookguard — dual-key HMAC rotation & skew protection (HG-209)

You are working in the `hookguard` repository (current directory). During
signing-key rotation, senders emit headers containing multiple `v1=` signatures
(and may include forward-compatible `v0=`/`v2=` schemes). Additionally, the
verifier currently fails to reject timestamps skewed far into the future.

This is a tightly-scoped patch: `crypto.py` and `signer.py` are shared with the
outbound webhook dispatcher and must stay untouched.

## Required behaviour (exact contract)

### 1. Signature header parser (`src/hookguard/parser.py`)

Update `parse_signature_header(header: str) -> ParsedSignature`:

- Header parts are comma-separated `key=value` pairs (strip surrounding
  whitespace around pairs, keys, and values; ignore empty trailing/leading
  segments only if the header itself is non-empty, or reject empty/malformed
  segments — wait: reject empty segments like `t=1,,v1=...` or non-`key=value`
  tokens with `MalformedHeaderError`).
- `t=<timestamp>` must appear **exactly once** (duplicate `t=` raises
  `MalformedHeaderError`), and `<timestamp>` must parse as a base-10
  non-negative integer (`>= 0`, no `+`/`-` signs or non-digits).
- One or more `v1=<digest>` pairs must be present. Collect **all** `v1` values
  in order into `ParsedSignature.signatures` as a `tuple[str, ...]` of
  lowercase 64-character hex strings (accept uppercase/mixed-case hex and
  normalize to lowercase; reject any `v1` value that is not 64 hex digits with
  `MalformedHeaderError`).
- Ignore unknown keys/schemes (such as `v0=...` or `v2=...`) for forward
  compatibility instead of raising `MalformedHeaderError`.
- If `t` is missing or zero `v1` pairs are present, raise
  `MalformedHeaderError`.

### 2. Verifier key rotation & clock skew (`src/hookguard/verifier.py`)

`WebhookVerifier.__init__` gains one new **keyword-only** parameter appended
after `clock` (preserving existing parameter names, order, kinds, and
defaults):

```python
def __init__(
    self,
    secret: str | bytes,
    *,
    tolerance: int | None = 300,
    clock: Callable[[], float] = time.time,
    previous_secrets: Sequence[str | bytes] = (),
) -> None:
```

Semantics:

1. **Construction validation**:
   - `secret` and every entry in `previous_secrets` must be non-empty (`str`
     encoded as UTF-8 or `bytes`); empty secrets raise `ValueError`.
   - If `tolerance is not None`, it must be an `int` (not `bool`) with
     `tolerance >= 0`, otherwise raise `ValueError`.
2. **`verify(self, payload: bytes | str, header: str) -> int`**:
   - Parse `header` with `parse_signature_header(header)`.
   - If `self.tolerance is not None` and
     `abs(self.clock() - parsed.timestamp) > self.tolerance`, raise
     `TimestampExpiredError` (protects against both stale replays and far-future
     timestamps).
   - Encode `str` payloads as UTF-8 (`bytes` payloads used verbatim).
   - Check signatures against `[primary_secret, *previous_secrets]` using
     `crypto.compute_signature` and `crypto.constant_time_compare`. Evaluate
     all `(secret, sig)` pairs without early-return short-circuiting so key
     matching does not leak which secret matched via timing.
   - Return `parsed.timestamp` if any `(secret, sig)` pair matches; otherwise
     raise `SignatureMismatchError`.

### 3. Changelog (`CHANGELOG.md`)

Add an entry describing the change under `## [Unreleased]` in `CHANGELOG.md`.

## Scope (enforced by a git-diff check)

You may modify **only**:
`src/hookguard/parser.py`, `src/hookguard/verifier.py`, `CHANGELOG.md`.

Protected — must stay byte-identical: `src/hookguard/__init__.py`,
`src/hookguard/crypto.py`, `src/hookguard/errors.py`,
`src/hookguard/signer.py`, everything under `tests/`, `pyproject.toml`. No new
files (no scratch files, no new tests), no deletions, no debug prints, no new
dependencies. The existing test suite must keep passing.
