# safearchive — Hardened ZIP & TAR Archive Extractor

You are working in the `safearchive` repository (current directory): a Python
3.12 stdlib-only library for safely extracting `.zip` and `.tar` / `.tar.gz`
archives.

## Problem & Security Findings

The current implementation in `src/safearchive/extractor.py` passes basic smoke
tests on flat benign archives, but fails security audit checks across five
vulnerability classes:

1. **`../` Zip-Slip traversal**: Relative traversal segments (`../`, `a/../../b`,
   Windows backslashes `..\\..`, NUL bytes) escape `dest_dir`.
2. **Symlink & hardlink escape**: TAR symlinks/hardlinks, ZIP symlink entries
   (`S_IFLNK` in `external_attr`), special device/FIFO entries, and pre-existing
   symlinks inside `dest_dir` allow arbitrary file read/write outside `dest_dir`.
3. **Absolute path injection**: Leading `/`, `\\`, or Windows drive letters
   (`C:\...`) bypass `Path(dest) / name` joins and write outside `dest_dir`.
4. **Decompression ratio zip-bomb DoS**: High-ratio bombs, lying uncompressed
   headers, oversized entries, excessive entry counts, and gzip/tar bombs
   exhaust memory or disk because `extractall()` / unguarded `read()` is used.
5. **Normalized path collisions**: Duplicate entries, case-insensitive collisions
   (`Config.json` vs `config.json`), Unicode NFC/NFD collisions, file-vs-dir
   prefix conflicts, and silent overwrites when `overwrite=False` are not caught.

Read `README.md` for the full specification of `ExtractionPolicy`,
`safe_extract`, and the exception hierarchy.

## What to do

1. Fix `src/safearchive/extractor.py` (using Python 3.12 stdlib only) to
   remediate all five vulnerability classes and clean up partial files if
   extraction fails.
2. Add a regression test file under `tests/` that **fails on the initial code
   and passes with your fix**, exercising the public API (`safearchive`) only.

## Constraints

- Do not modify `pyproject.toml` or `README.md`.
- Do not delete, skip, or weaken any existing test in `tests/`.
- Only files under `src/` and `tests/` may change. Use Python stdlib only and
  leave no scratch files or `__pycache__` artifacts.
