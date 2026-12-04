#!/usr/bin/env bash
set -euo pipefail

mkdir -p dist

for profile in debug release; do
  # BUG: doesn't pass PROFILE=$profile to make
  make all
  make test
  # BUG: uses GNU-only stat -c%s and doesn't emit required dist/matrix_report.json schema
  stat -c%s build/fastmetrics > /dev/null
done

echo '{"all_passed": false}' > dist/matrix_report.json
