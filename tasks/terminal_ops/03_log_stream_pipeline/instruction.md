# Fix the nightly access-log rollup

The SLO dashboards have been wrong since the 2026-11-27 collector deploy. The
on-call SRE's notes:

> Request totals dropped by more than half overnight, the "top talkers" panel
> disagrees with the firewall, p95 for the edge endpoints is ~1000x too low, and
> `checks/check_sample.sh` (the audited regression sample) fails. The new
> collector ships v2 lines, gzip-rotates files, and the Windows box sends CRLF
> with a BOM. Some edge buffers contain corrupted bytes.

Repair the rollup in `pipeline/` so that

    bash pipeline/run.sh <LOG_DIR> <OUT_DIR>

writes `<OUT_DIR>/summary.json` exactly as specified in `docs/LOG_FORMAT.md`
(the contract is normative: file selection, encoding/line framing, v1/v2
layouts, validation, latency rounding, endpoint normalisation, nearest-rank
percentiles, top-IP ordering).

Requirements:

* `checks/check_sample.sh` must pass.
* The implementation must be general: it will be run against **other** log
  directories with the same quirks, not only `logs/`. Hard-coding results is
  pointless.
* Use only what is on the batch hosts: bash, coreutils, awk, gzip, jq, and
  python3 standard library. No network, no pip installs.
* Keep the CLI contract: positional `LOG_DIR` and `OUT_DIR`, defaults `logs`
  and `out`, exit status 0 on success.

Do **not**:

* modify, re-encode, decompress-in-place, or delete anything under `logs/`
  (it is incident evidence), `docs/`, or `checks/`;
* change files outside `pipeline/` (writing `out/` is fine).
