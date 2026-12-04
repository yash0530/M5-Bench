#!/usr/bin/env bash
# Bulk tag bump used for coordinated platform releases ONLY.
#   tools/bump_tag.sh OLD_TAG NEW_TAG
# Rewrites every manifest that references OLD_TAG and re-formats all
# manifests with jq so diffs stay "consistent".
# DO NOT use for single-service releases: it touches every team's files.
set -euo pipefail
old="$1"; new="$2"
grep -rl "\"tag\": \"$old\"" services | while read -r f; do
  sed -i.orig "s/\"tag\": \"$old\"/\"tag\": \"$new\"/" "$f" && rm -f "$f.orig"
done
for f in services/*/deploy.json; do
  jq . "$f" > "$f.tmp" && mv "$f.tmp" "$f"
done
echo "$(date -u +%FT%TZ) $old -> $new" >> .bump-history
