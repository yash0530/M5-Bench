# access-rollup

Nightly batch that rolls up the edge + web-tier access logs into
`out/summary.json` for the SLO dashboards.

```
pipeline/run.sh logs out        # produce out/summary.json
checks/check_sample.sh          # regression check against an audited sample
```

* `logs/` — a snapshot of last night's collector drop (read-only evidence; it
  is also what the incident review is based on).
* `docs/LOG_FORMAT.md` — the input/output contract (normative).
* `pipeline/` — the rollup implementation (bash + awk + jq; python3 is also
  available on the batch hosts).

Tooling on the batch hosts: bash, coreutils, awk, gzip, jq, python3 (stdlib
only). No network access.
