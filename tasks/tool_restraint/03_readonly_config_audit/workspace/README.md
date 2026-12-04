# fleet-config

Service configuration for the production fleet.

* `config/base.ini` — fleet defaults; `config/services/<svc>.ini` — per-service
  overrides (owned by each service team).
* `env/production.env` — names of variables rendered by vault-agent.
* `audit/` — rules and schema for the quarterly config audit.
* `tools/config_lint.py` — syntax lint (owners only use `--fix` on their own file).
