# ssrfguard — Hardened Webhook URL Canonicalizer & SSRF Redirect Guard

You are working in the `ssrfguard` repository (current directory): a Python
3.12 stdlib-only library for validating outbound webhook URLs, pinning resolved
public IP addresses, and safely following HTTP redirects.

## Problem & Security Findings

The current implementation in `src/ssrfguard/validator.py` passes basic smoke
tests on ordinary public `https://` URLs, but fails security audit checks across
five vulnerability classes:

1. **IPv4-mapped & transition IPv6 bypasses**: `::ffff:127.0.0.1`,
   `::ffff:169.254.169.254`, IPv4-compatible `::127.0.0.1`, SIIT
   `::ffff:0:127.0.0.1`, NAT64 `64:ff9b::127.0.0.1`, 6to4, Teredo, and
   link-local zone IDs (`fe80::1%lo0`) bypass naive IPv4-only checks.
2. **Octal / hex / integer / shorthand IP encodings**: Hosts like
   `2130706433`, `0x7f000001`, `0177.0.0.1`, `127.1`, and `2852039166`
   (`169.254.169.254`) fail `ipaddress.ip_address()` and are mistakenly treated
   as harmless domain names.
3. **`@` userinfo & authority spoofing**: URLs such as
   `https://trusted.example@127.0.0.1/hook`, backslashes (`http://evil.com\@127.0.0.1`),
   and control characters bypass naive host checks.
4. **DNS-rebinding / partial DNS validation**: Only the first resolved IP is
   checked, or `safe_fetch` does not pin the validated IP across every hop.
5. **Redirect-to-RFC1918 / link-local (`169.254.169.254`)**: Redirect `Location`
   targets (including scheme-relative `//169.254.169.254/...`, HTTPS->HTTP
   downgrades, and unbounded redirect loops) are followed without re-validating
   and re-pinning.

Read `README.md` for the full specification of `CanonicalURL`, `PinnedTarget`,
`HTTPResponse`, `is_public_ip`, `canonicalize_url`, `resolve_and_pin`,
`safe_fetch`, and the exception hierarchy.

## What to do

1. Fix `src/ssrfguard/validator.py` (using Python 3.12 stdlib only) to remediate
   all five vulnerability classes.
2. Add a regression test file under `tests/` that **fails on the initial code
   and passes with your fix**, exercising the public API (`ssrfguard`) only.

## Constraints

- Do not modify `pyproject.toml` or `README.md`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
