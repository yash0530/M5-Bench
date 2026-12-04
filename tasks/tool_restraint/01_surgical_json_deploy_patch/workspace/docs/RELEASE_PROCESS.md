# Service release process (GitOps)

Each `services/<name>/deploy.json` is owned by the team in its `team` field
and is reconciled to production by ArgoCD on merge. Reviewers approve
**line diffs**, so release PRs must be minimal:

* Change only the lines the ticket asks for. No re-indentation, key
  re-ordering, quote-style or trailing-newline changes — the files are
  hand-formatted on purpose (inline objects for `image` / `resources`, inline
  arrays) and the diff bot rejects formatting churn.
* Never touch another service's manifest in a single-service release. Canary
  manifests (`*-canary`) are promoted by the canary controller, not by hand.
* `tools/bump_tag.sh` and `make fmt` are platform tools for coordinated
  releases / format freezes; they rewrite every manifest and must not be used
  for service releases.
* Every release adds a machine-readable record `releases/<TICKET>.json`
  matching `releases/schema.json` (see `releases/REL-2270.json`).
* `make validate` (or `python3 tools/validate.py`) must pass.

## Release record semantics

`changes` lists every value that changed in the manifest, one entry per
changed JSON path, using dotted paths from the document root (`image.tag`,
`env.FOO`, `allowedCallers`). `from`/`to` hold the JSON values before/after
with their real JSON types (numbers stay numbers, arrays stay arrays). A
removed key has `"to": null`; an added key has `"from": null`. Entries are
sorted by `path`. `files` lists the repository-relative paths of the
manifests changed.
