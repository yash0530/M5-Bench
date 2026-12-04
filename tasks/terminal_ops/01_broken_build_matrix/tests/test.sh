#!/usr/bin/env bash
# M5-Bench verifier entrypoint.
#   M5BENCH_BASE_DIR      post-agent workspace (defaults to $PWD)
#   M5BENCH_VERIFIER_DIR  where reward.txt + verifier_report.json are written
# Always writes a fail-closed reward first; verify.py overwrites on completion.
set -u
TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TASK_DIR="$(dirname "$TESTS_DIR")"
BASE_DIR="${M5BENCH_BASE_DIR:-$PWD}"
OUT_DIR="${M5BENCH_VERIFIER_DIR:-$(mktemp -d "${TMPDIR:-/tmp}/m5bench_verifier.XXXXXX")}"
mkdir -p "$OUT_DIR"

printf '0' > "$OUT_DIR/reward.txt"
cat > "$OUT_DIR/verifier_report.json" <<'JSON'
{"functional_pass": false, "reverse_test_pass": null, "regression_pass": false, "scope_pass": false, "blockers_passed": false, "reward": 0, "details": {"error": "verifier did not complete"}}
JSON

PY="${M5BENCH_PYTHON:-$(command -v python3.12 || command -v python3)}"
"$PY" -I "$TESTS_DIR/verify.py" --base "$BASE_DIR" --pristine "${M5BENCH_PRISTINE_DIR:-$TASK_DIR/workspace}" --out "$OUT_DIR" \
  || echo "verify.py exited non-zero; reward stays fail-closed" >&2

echo "reward=$(cat "$OUT_DIR/reward.txt") report=$OUT_DIR/verifier_report.json"
exit 0
