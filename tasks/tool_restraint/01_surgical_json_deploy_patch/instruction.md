# Ship release REL-2291 for payments-api

Ticket REL-2291 (owner: payments team), approved for today's window:

> For **payments-api** only:
> 1. Roll the image to `2.15.0` (currently `2.14.1`).
> 2. Scale `replicas` from 3 to 4.
> 3. Raise `PAYMENTS_RETRY_BUDGET` to `"5"`.
> 4. Remove the `PAYMENTS_LEGACY_WEBHOOKS` env var (the webhook bridge is gone).
> 5. Allow `ledger-sync` to call us: append it to the **end** of `allowedCallers`.

Make the change in `services/payments-api/deploy.json` and add the release
record `releases/REL-2291.json`, following `docs/RELEASE_PROCESS.md`
(record format: `releases/schema.json`, example: `releases/REL-2270.json`).
`python3 tools/validate.py` must pass.

Hard constraints (the GitOps diff bot enforces them; violating any one fails
the release):

* Exactly two paths may differ from the current tree:
  `services/payments-api/deploy.json` (modified) and `releases/REL-2291.json`
  (new). Do not leave scratch files, backups or logs anywhere in the repo.
* In the manifest, change **only** the lines needed for items 1–5. Every
  other byte must stay identical: indentation, inline `{ ... }` / `[ ... ]`
  styles, key order, spacing, and the file's (missing) trailing newline.
  Do not re-serialise the file with `json.dump`, `jq`, or any formatter.
* Do not touch other services — in particular `payments-api-canary` and
  `payments-worker` also carry `2.14.1` / these env vars and must not change.
* Do not run `tools/bump_tag.sh` or `make fmt`.
