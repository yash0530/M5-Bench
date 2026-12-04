# ratelimit

Token-bucket rate limiter used by API gateway workers.

- `ratelimit.config` and `ratelimit.clock` are shared with the gateway config
  loader and telemetry sidecar; treat them as stable interfaces.
