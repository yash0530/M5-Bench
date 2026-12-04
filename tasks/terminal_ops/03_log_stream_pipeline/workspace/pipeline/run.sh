#!/usr/bin/env bash
# Nightly access-log rollup.
#   usage: pipeline/run.sh [LOG_DIR] [OUT_DIR]
# Writes OUT_DIR/summary.json (contract: docs/LOG_FORMAT.md).
set -euo pipefail

LOG_DIR="${1:-logs}"
OUT_DIR="${2:-out}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

mkdir -p "$OUT_DIR"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

: > "$WORK/files.txt"
for f in "$LOG_DIR"/access*.log; do
  [ -f "$f" ] || continue
  basename "$f" >> "$WORK/files.txt"
done

# 1. parse every line into tagged records (R = request, M = malformed)
: > "$WORK/records.tsv"
while IFS= read -r name; do
  LC_ALL=C awk -f "$HERE/aggregate.awk" "$LOG_DIR/$name" >> "$WORK/records.tsv"
done < "$WORK/files.txt"

malformed=$(grep -c '^M' "$WORK/records.tsv" || true)
grep '^R' "$WORK/records.tsv" | cut -f2- > "$WORK/requests.tsv" || true
# requests.tsv: endpoint \t status \t latency_ms \t ip

# 2. per-endpoint stats (input sorted by endpoint, then latency ascending)
LC_ALL=C sort -t "$(printf '\t')" -k1,1 -k3,3n "$WORK/requests.tsv" \
  | LC_ALL=C awk -F'\t' -f "$HERE/endpoint_stats.awk" > "$WORK/endpoints.tsv"

# 3. status classes
awk -F'\t' '{ c[substr($2,1,1) "xx"]++ } END { for (k in c) printf "%s\t%d\n", k, c[k] }' \
  "$WORK/requests.tsv" > "$WORK/classes.tsv"

# 4. top talkers
cut -f4 "$WORK/requests.tsv" | sort | uniq -c | sort -rn | head -5 \
  | awk '{ printf "%s\t%s\n", $2, $1 }' > "$WORK/top_ips.tsv"

# 5. render
jq -n \
  --argjson malformed "${malformed:-0}" \
  --rawfile files "$WORK/files.txt" \
  --rawfile endpoints "$WORK/endpoints.tsv" \
  --rawfile classes "$WORK/classes.tsv" \
  --rawfile ips "$WORK/top_ips.tsv" '
  def rows($s): $s | split("\n") | map(select(length > 0) | split("\t"));
  {
    files: (rows($files) | map(.[0]) | sort),
    total_requests: (rows($endpoints) | map(.[1] | tonumber) | add // 0),
    malformed_lines: $malformed,
    status_classes: (rows($classes) | map({key: .[0], value: (.[1] | tonumber)}) | from_entries),
    endpoints: (rows($endpoints) | map({key: .[0], value: {
        count: (.[1] | tonumber),
        errors: (.[2] | tonumber),
        error_rate: (.[3] | tonumber),
        p50_ms: (.[4] | tonumber),
        p95_ms: (.[5] | tonumber)}}) | from_entries),
    top_ips: (rows($ips) | map({ip: .[0], count: (.[1] | tonumber)}))
  }' > "$OUT_DIR/summary.json"

echo "wrote $OUT_DIR/summary.json"
