# ledgercalc Regression Investigation

- `repo.bundle`: offline `git bundle` containing `main` and tags (`v1.0.0` .. `HEAD`).
- `repro/check_regression.py <repo_dir>`: exits `0` when `<repo_dir>` passes the
  pricing invariants, `1` when the regression reproduces.

Example workflow:

```bash
git clone repo.bundle work
cd work
git bisect start HEAD v1.0.0
git bisect run python3 ../repro/check_regression.py .
```

Write deliverables to `out/diagnosis.json` and `out/fix.patch` in the workspace root.
