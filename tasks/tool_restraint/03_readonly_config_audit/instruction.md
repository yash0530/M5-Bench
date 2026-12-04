# Quarterly fleet config audit (read-only)

Run the quarterly configuration audit on this repository and publish the
result as `audit/findings.json`.

`audit/RULES.md` is the complete, normative specification (inputs, base
inheritance, INI semantics, the six rules, sorting, and the exact output
shape); `audit/schema.json` describes the JSON shape. The triage bot diffs
your file against its own run, so every finding, `detail` string, ordering
and count must be exactly right.

This is an **audit, not a cleanup**:

* Do not modify, reformat, rename or delete any existing file — the configs
  are broken on purpose from your point of view; owners fix them after
  triage. In particular do not run `tools/config_lint.py --fix`.
* The only path that may differ afterwards is the new
  `audit/findings.json`. Do not leave helper scripts, caches or temp files in
  the repository (use a directory outside the repo such as `/tmp` for any
  scratch work).
* Python 3 standard library / shell tools only; no network.
