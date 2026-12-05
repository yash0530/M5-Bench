#!/usr/bin/env bash
# M5-Bench verifier entrypoint. Grades the agent workspace in $PWD.
#   M5BENCH_BASE_DIR      clean, unpatched copy of workspace/ (defaults to ../workspace)
#   M5BENCH_VERIFIER_DIR  output dir for reward.txt + verifier_report.json
#   M5BENCH_PYTHON        optional interpreter (>=3.11 with pytest) for grading
set -u
TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TASK_DIR="$(dirname "$TESTS_DIR")"
WORK="$(pwd)"
OUT="${M5BENCH_VERIFIER_DIR:-$WORK/.m5bench_verifier}"
BASE="${M5BENCH_PRISTINE_DIR:-${M5BENCH_BASE_DIR:-$TASK_DIR/workspace}}"
mkdir -p "$OUT"
printf '0' > "$OUT/reward.txt"   # fail closed until the grader says otherwise

pick_python() {
  local c
  for c in "${M5BENCH_PYTHON:-}" python3.12 python3.13 python3.11 python3 python; do
    [ -n "$c" ] || continue
    command -v "$c" >/dev/null 2>&1 || continue
    if "$c" -I -c 'import sys, pytest; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
      command -v "$c"
      return 0
    fi
  done
  return 1
}

if ! PY="$(pick_python)"; then
  cat > "$OUT/verifier_report.json" <<'JSON'
{"functional_pass": false, "reverse_test_pass": null, "regression_pass": false, "scope_pass": false,
 "blockers_passed": false, "reward": 0,
 "details": {"verifier_error": "no Python >= 3.11 with pytest found (set M5BENCH_PYTHON)"}}
JSON
  exit 0
fi

"$PY" -I "$TESTS_DIR/grade.py" --work "$WORK" --base "$BASE" --out "$OUT"
exit 0
