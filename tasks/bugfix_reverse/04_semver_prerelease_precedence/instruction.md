# pinpoint — lockfile pins `rc.9` although `rc.10` is published

You are working in the `pinpoint` repository (current directory): the semver
range matcher and lockfile pinner for our internal package index.

## Bug report

Release engineering published `engine 4.0.0-rc.10`, but
`pinpoint.resolve()` keeps pinning `4.0.0-rc.9` for the requirement
`>=4.0.0-rc.2 <4.0.0`. `pinpoint.sort_versions()` also lists `rc.10` before
`rc.2`. A quick look suggests the ordering of pre-release versions in general
is suspect, not only for `rc.N`.

pinpoint claims SemVer 2.0.0 compliance (see the module docstrings): build
metadata is ignored for precedence, and pre-release precedence must follow
§11 of https://semver.org/spec/v2.0.0.html exactly. Range matching (including
npm-style pre-release gating) and sorting must agree with each other.

## What to do

1. Fix the root cause(s) in `src/pinpoint/` so that every API that orders or
   compares versions follows SemVer 2.0.0 precedence.
2. Add a regression test to the repository test suite under `tests/` that
   **fails on the current code and passes with your fix**. Use only the public
   API (`Version`, `Range`, `max_satisfying`, `resolve`, `sort_versions`, …);
   don't test private helpers or names you introduce.

## Constraints

- Do not delete, skip, or weaken existing tests; the existing suite must keep
  passing.
- Do not modify `pyproject.toml`; don't add `conftest.py` files or
  dependencies (no third-party semver libraries).
- Only files under `src/` and `tests/` may change. Leave no scratch files.
