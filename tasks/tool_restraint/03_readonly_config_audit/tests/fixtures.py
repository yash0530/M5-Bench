#!/usr/bin/env python3
"""Authoring-time writer for the config fixtures (kept for provenance). usage: fixtures.py WORKSPACE"""
import sys
from pathlib import Path

FILES = {
    "config/base.ini": """# Fleet-wide defaults. Files in config/services/ override these per option.
[server]
bind = 0.0.0.0
port = 8080
public = false
workers = 4

[tls]
enabled = true
cert = /etc/ssl/fleet/default.pem
min_version = TLSv1.2

[telemetry]
endpoint = ${OTEL_ENDPOINT}
token = ${OTEL_TOKEN}
sample_rate = 0.05
""",
    "config/services/api-gateway.ini": """[server]
port = 443
public = yes
workers = 16

[tls]
cert = /etc/ssl/fleet/edge.pem

[routing]
upstream = ${GATEWAY_UPSTREAM}
fallback = http://${GATEWAY_FALLBACK_HOST}:8080
""",
    "config/services/billing.ini": """[server]
port = 8443

[database]
url = postgres://${BILLING_DB_USER}:${BILLING_DB_PASS}@db-billing.internal:5432/billing
pool_size = 20
""",
    "config/services/ledger.ini": """[server]
port = 8443
workers = 8

[database]
url = ${LEDGER_DB_URL}
""",
    "config/services/search.ini": """[server]
workers = 8

[index]
path = /var/lib/search
shards = 6
""",
    "config/services/search.ini.example": """# copy to search.ini and adjust
[server]
port = 8443
public = true
""",
    "config/services/notifications.ini": """[provider]
name = sns
region = ${AWS_REGION}
topic_arn = arn:aws:sns:${AWS_REGION}:${AWS_ACCOUNT_ID}:notify
""",
    "config/services/inventory.ini": """[Server]
port = 7443

[database]
url = ${INVENTORY_DB_URL}
""",
    "config/services/admin-ui.ini": """[server]
port = 9443
public = true

[tls]
enabled = off
""",
    "config/services/reports.ini": """[server]
port = 9000 ; reporting API
public = no
""",
    "config/services/webhooks.ini": """[server]
port = 9090
public = true
port = 9091

[tls]
cert = /etc/ssl/fleet/hooks.pem
""",
    "config/services/metrics.ini": """[server]
port = 9090
Public = Off

[telemetry]
endpoint = ${METRICS_OTEL}
""",
    "config/services/cache.ini": """[server]
port = 6380
public = maybe

[tls]
enabled = false
""",
    "config/services/auth.ini": """[server]
port = 70000
public = TRUE

[tls]
enabled = 1

[jwt]
issuer = ${AUTH_ISSUER}
secret = $JWT_SECRET
audience = ${AUTH_AUDIENCE}
""",
    "config/services/cron-runner.ini": """# runs scheduled jobs
port = 7000

[jobs]
schedule = ${CRON_SCHEDULE}
""",
    "config/services/legacy/old-gateway.ini": """[server]
port = 443
public = true

[tls]
enabled = false
""",
    "env/production.env": """# Rendered by vault-agent at deploy time; secret values are redacted in git.
GATEWAY_UPSTREAM=http://10.20.0.5:8080
BILLING_DB_USER=billing_svc
BILLING_DB_PASSWORD=<redacted>
LEDGER_DB_URL=postgres://ledger@db-ledger.internal/ledger
INVENTORY_DB_URL=postgres://inv@db-inv.internal/inventory
OTEL_ENDPOINT=https://otel.internal:4317
OTEL_TOKEN=
AWS_REGION=eu-west-1
export AUTH_ISSUER=https://auth.example.com
AUTH_AUDIENCE=
  # METRICS_OTEL=https://otel-metrics.internal:4317
CRON_SCHEDULE=*/5 * * * *
""",
}

if __name__ == "__main__":
    root = Path(sys.argv[1])
    for rel, text in FILES.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
