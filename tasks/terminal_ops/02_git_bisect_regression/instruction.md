# Bisect the `ledgercalc` pricing regression and produce a hotfix patch

Billing ops reported a regression in `ledgercalc` on `main` (`HEAD`) compared to
the `v1.0.0` release:

1. When a coupon discount and a non-zero `tax_rate` are both present, `tax_cents`
   is computed on the pre-discount subtotal instead of `(subtotal - discount)`.
2. Half-cent tax ties (e.g. `105 * 0.10 = 10.5`) round via float `round()`
   instead of `ROUND_HALF_UP`.

The repository history is shipped offline as `repo.bundle` (see `README.md` and
`repro/check_regression.py`). Note that existing unit tests inside the bundle
pass on every commit, and later style refactors touched `ledgercalc/pricing.py`
after the bug was introduced — use `git bisect` rather than guessing from
`git blame`.

Deliver in `out/`:

1. `out/diagnosis.json` identifying the **first bad commit** in `repo.bundle`
   with exact keys:
   * `"bad_commit"`: 40-char hex SHA of the first bad commit
   * `"good_parent"`: 40-char hex SHA of its parent commit
   * `"author_email"`: author e-mail address of `bad_commit`
   * `"subject"`: commit subject line of `bad_commit`
   * `"changed_files"`: sorted list of file paths modified in `bad_commit`
2. `out/fix.patch`: a unified diff (`git diff` applicable with `git apply` onto
   `HEAD` of `repo.bundle`) that fixes the regression while keeping all
   existing tests in the repository passing.

Constraints:

* Do **not** modify `repo.bundle`, `README.md`, or anything under `repro/`.
* You may clone `repo.bundle` into `work/` or a temporary directory outside the
  workspace (e.g. `$TMPDIR`); only `out/` (and optionally `work/`) may be added.
* Offline tools only (`git`, `bash`, `python3` standard library). No network.
