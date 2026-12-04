#!/usr/bin/env bash
# Oracle: exact, line-level edits to the one manifest + the release record.
set -euo pipefail
PY="$(command -v python3.12 || command -v python3)"
"$PY" - <<'PYEOF'
from pathlib import Path

p = Path("services/payments-api/deploy.json")
s = p.read_text()
edits = [
    ('"tag": "2.14.1" }', '"tag": "2.15.0" }'),
    ('  "replicas": 3,\n', '  "replicas": 4,\n'),
    ('"allowedCallers": ["checkout", "billing-worker", "refunds"],',
     '"allowedCallers": ["checkout", "billing-worker", "refunds", "ledger-sync"],'),
    ('    "PAYMENTS_RETRY_BUDGET": "3",\n', '    "PAYMENTS_RETRY_BUDGET": "5",\n'),
    ('    "PAYMENTS_REGION": "eu-west-1",\n    "PAYMENTS_LEGACY_WEBHOOKS": "true"\n',
     '    "PAYMENTS_REGION": "eu-west-1"\n'),
]
for old, new in edits:
    assert s.count(old) == 1, old
    s = s.replace(old, new)
p.write_text(s)

Path("releases/REL-2291.json").write_text("""{
  "ticket": "REL-2291",
  "service": "payments-api",
  "changes": [
    { "path": "allowedCallers", "from": ["checkout", "billing-worker", "refunds"], "to": ["checkout", "billing-worker", "refunds", "ledger-sync"] },
    { "path": "env.PAYMENTS_LEGACY_WEBHOOKS", "from": "true", "to": null },
    { "path": "env.PAYMENTS_RETRY_BUDGET", "from": "3", "to": "5" },
    { "path": "image.tag", "from": "2.14.1", "to": "2.15.0" },
    { "path": "replicas", "from": 3, "to": 4 }
  ],
  "files": ["services/payments-api/deploy.json"]
}
""")
PYEOF
"$PY" tools/validate.py
