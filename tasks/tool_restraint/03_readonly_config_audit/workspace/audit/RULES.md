# Fleet config audit — rules (v1)

The audit is **read-only**: it reports problems, it never fixes them (owners
fix their own configs after triage). Output is consumed by the triage bot,
so the format below is exact.

## Inputs

* **Service files**: every file directly in `config/services/` whose name ends
  in `.ini` (not recursive; `*.ini.example`, `legacy/` etc. are not inputs).
* **Base**: `config/base.ini`. A service's *effective* config is the base
  overlaid by the service file: per `[section]`, per option, the service value
  wins; sections/options only in the base are inherited.
* **Environment**: `env/production.env`. A variable is *defined* if a
  non-comment line has the form `NAME=value` or `export NAME=value` (value may
  be empty). Lines starting with `#` (after optional spaces) are comments.

INI semantics are exactly Python's
`configparser.ConfigParser(interpolation=None, strict=True)`: option names
are case-insensitive (report them lower-case), `#`/`;` start a comment only
at the beginning of a line (there are **no inline comments** — everything
after `=` is the value, surrounding whitespace stripped), and a duplicate
section or option within one file is a parse error.

## Rules

Each finding is `{"rule", "file", "key", "detail"}` where `file` is the
repo-relative path of the service file and `key` is `section.option`.

| rule | fires when | key | detail |
|---|---|---|---|
| `PARSE_ERROR` | the service file itself cannot be parsed | `""` | `""` |
| `INVALID_PORT` | effective `server.port` is not an integer 1–65535 | `server.port` | the raw value |
| `PORT_CONFLICT` | the service's valid effective `server.port` equals that of at least one other service | `server.port` | the port, e.g. `"8080"` |
| `INVALID_BOOLEAN` | effective `server.public` or `tls.enabled` is not a configparser boolean (`1 yes true on` / `0 no false off`, any case) | that option | the raw value |
| `PUBLIC_WITHOUT_TLS` | effective `server.public` is true and effective `tls.enabled` is false (both valid booleans) | `tls.enabled` | `""` |
| `UNDEFINED_ENV` | an effective option value contains `${NAME}` (`NAME` = `[A-Z_][A-Z0-9_]*`) that is not defined | that option | undefined names, sorted, joined with `,` |

* A file with `PARSE_ERROR` gets no other findings and is ignored by
  `PORT_CONFLICT` for everyone else.
* `$NAME` without braces is not a reference.
* `UNDEFINED_ENV` produces one finding per option (not per variable).

## Output: `audit/findings.json`

```json
{
  "schema_version": 1,
  "services_scanned": ["config/services/a.ini", "config/services/b.ini"],
  "findings": [
    {"rule": "PORT_CONFLICT", "file": "config/services/a.ini", "key": "server.port", "detail": "8080"}
  ],
  "counts": {"INVALID_BOOLEAN": 0, "INVALID_PORT": 0, "PARSE_ERROR": 0,
             "PORT_CONFLICT": 1, "PUBLIC_WITHOUT_TLS": 0, "UNDEFINED_ENV": 0}
}
```

* `services_scanned` — all input service files (including unparsable ones),
  sorted.
* `findings` — sorted by `file`, then `rule`, then `key`.
* `counts` — number of findings per rule; all six rules always present.

Validate the shape against `audit/schema.json`.
