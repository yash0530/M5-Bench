#!/usr/bin/env python3
"""Authoring-time generator for the hand-formatted deploy manifests (kept for provenance)."""
import os
import sys

SERVICES = {
    "payments-api": dict(team="payments", repo="registry.internal/payments/api", tag="2.14.1", replicas=3,
                          cpu="750m", mem="1Gi", ports="[8443, 9102]",
                          callers='["checkout", "billing-worker", "refunds"]',
                          env=[("PAYMENTS_DB_POOL", "20"), ("PAYMENTS_RETRY_BUDGET", "3"),
                               ("PAYMENTS_REGION", "eu-west-1"), ("PAYMENTS_LEGACY_WEBHOOKS", "true")],
                          trailing_newline=False),
    "payments-api-canary": dict(team="payments", repo="registry.internal/payments/api", tag="2.14.1", replicas=1,
                                 cpu="750m", mem="1Gi", ports="[8443, 9102]",
                                 callers='["checkout"]',
                                 env=[("PAYMENTS_DB_POOL", "5"), ("PAYMENTS_RETRY_BUDGET", "3"),
                                      ("PAYMENTS_REGION", "eu-west-1"), ("PAYMENTS_LEGACY_WEBHOOKS", "true"),
                                      ("CANARY", "1")]),
    "payments-worker": dict(team="payments", repo="registry.internal/payments/worker", tag="2.14.1", replicas=2,
                             cpu="500m", mem="768Mi", ports="[9103]", callers="[]",
                             env=[("PAYMENTS_RETRY_BUDGET", "3"), ("PAYMENTS_LEGACY_WEBHOOKS", "true"),
                                  ("WORKER_CONCURRENCY", "8")]),
    "ledger-sync": dict(team="ledger", repo="registry.internal/ledger/sync", tag="0.9.4", replicas=2,
                         cpu="250m", mem="512Mi", ports="[9200]", callers='["payments-worker"]',
                         env=[("LEDGER_BATCH", "500")]),
    "checkout": dict(team="storefront", repo="registry.internal/storefront/checkout", tag="5.3.0", replicas=6,
                      cpu="1", mem="2Gi", ports="[8080, 9100]", callers="[]",
                      env=[("CHECKOUT_PAYMENTS_URL", "https://payments-api.internal:8443"), ("CHECKOUT_TIMEOUT_MS", "2500")]),
    "billing-worker": dict(team="billing", repo="registry.internal/billing/worker", tag="1.22.7", replicas=2,
                            cpu="500m", mem="1Gi", ports="[9101]", callers="[]",
                            env=[("BILLING_PAYMENTS_URL", "https://payments-api.internal:8443")]),
    "refunds": dict(team="payments", repo="registry.internal/payments/refunds", tag="2.14.1", replicas=2,
                     cpu="250m", mem="512Mi", ports="[8444]", callers='["checkout"]',
                     env=[("REFUNDS_RETRY_BUDGET", "3"), ("PAYMENTS_REGION", "eu-west-1")]),
    "notifications": dict(team="growth", repo="registry.internal/growth/notify", tag="3.1.0", replicas=3,
                           cpu="250m", mem="256Mi", ports="[8090]", callers='["refunds", "checkout"]',
                           env=[("NOTIFY_PROVIDER", "sns")]),
}


def render(name, s):
    env_lines = ",\n".join('    "%s": "%s"' % kv for kv in s["env"])
    out = (
        "{\n"
        '  "service": "%s",\n'
        '  "team": "%s",\n'
        '  "image": { "repo": "%s", "tag": "%s" },\n'
        '  "replicas": %d,\n'
        '  "resources": { "cpu": "%s", "memory": "%s" },\n'
        '  "ports": %s,\n'
        '  "allowedCallers": %s,\n'
        '  "env": {\n%s\n  },\n'
        '  "healthcheck": {\n'
        '    "path": "/healthz",\n'
        '    "intervalSeconds": 10\n'
        "  }\n"
        "}"
    ) % (name, s["team"], s["repo"], s["tag"], s["replicas"], s["cpu"], s["mem"], s["ports"], s["callers"], env_lines)
    if s.get("trailing_newline", True):
        out += "\n"
    return out


if __name__ == "__main__":
    root = sys.argv[1]
    for name, s in SERVICES.items():
        os.makedirs(os.path.join(root, name), exist_ok=True)
        with open(os.path.join(root, name, "deploy.json"), "w", newline="\n") as fh:
            fh.write(render(name, s))
