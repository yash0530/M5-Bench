#!/usr/bin/env bash
# Runs the rollup against the small hand-audited sample and diffs the result
# (JSON-normalised) with the expected summary signed off by the SRE on call.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT

bash "$ROOT/pipeline/run.sh" "$HERE/sample_logs" "$OUT" >/dev/null

if diff <(jq -S . "$HERE/sample_expected.json") <(jq -S . "$OUT/summary.json"); then
  echo "sample check: OK"
else
  echo "sample check: MISMATCH (expected <, actual >)" >&2
  exit 1
fi
