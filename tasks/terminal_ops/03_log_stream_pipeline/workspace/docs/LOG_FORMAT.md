# Access-log rollup: input format & output contract

Owner: platform-observability · Last reviewed: 2026-11-29

The nightly rollup (`pipeline/run.sh LOG_DIR OUT_DIR`) reads every access log
shipped by the collectors and writes `OUT_DIR/summary.json`. Downstream
dashboards and the SLO burn-rate alerting read that file verbatim, so the
contract below is normative.

## 1. Which files are inputs

A regular file in `LOG_DIR` is an input **iff its basename matches the regex**

    ^access[^/]*\.log(\.[0-9]+)?(\.gz)?$

Examples: `access.log`, `access.log.1`, `access.log.2.gz`, `access-edge.log`,
`access-edge.log.1.gz`. Anything else (`error.log`, `access.log.old`,
`access.log.swp`, ...) is **not** an input. Files ending in `.gz` are gzip
compressed. Rotation order does not matter; every input file is read in full.

## 2. Encoding & line framing

* Files may start with a UTF-8 byte-order mark (`EF BB BF`); it is not data.
* Line endings are `\n` or `\r\n` (the Windows collector). A final line without
  a trailing newline is still a line.
* A line whose bytes are not valid UTF-8 is **malformed** (corrupted collector
  buffer); count it, do not try to repair it.
* After removing the line ending, a line that is empty or contains only spaces/
  tabs is ignored (not counted anywhere). A line whose first non-blank
  character is `#` is a header comment and is ignored.

## 3. Record layouts

Fields are separated by one or more spaces and/or tabs. The layout is decided
purely by field count:

| fields | version | layout |
|---|---|---|
| 7 | v1 (legacy web tier) | `ts ip method path status bytes latency_ms` |
| 8 | v2 (since the 2026-11-27 collector deploy) | `ts host ip method path status bytes latency_s` |

Any other field count is malformed. Note that v2 inserted `host` as the
**second** column, so every later column is shifted by one, and that v2 logs
latency in **seconds** (decimal), not milliseconds.

A record is malformed unless **all** of these hold:

* `ts` matches `^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?Z$`
* `method` is one of `GET POST PUT PATCH DELETE HEAD OPTIONS`
* `path` starts with `/`
* `status` is exactly three digits, `100`–`599`
* `bytes` is all digits or a single `-`
* v1 `latency_ms` is all digits; v2 `latency_s` matches `^[0-9]+(\.[0-9]+)?$`

`ip` and `host` are not validated.

### Latency normalisation

All latencies are reported in integer milliseconds. v1 values are used as-is.
v2 values are `latency_s × 1000` rounded to the nearest integer, **ties
rounding up** (`0.0125` → `13`, `0.0124` → `12`). Compute this from the decimal
string exactly; binary floating point gets ties wrong.

### Endpoint key

`endpoint = method + " " + normalized_path`, where the path is normalised by:

1. cutting everything from the first `?` or `#`;
2. splitting on `/` and replacing every segment made **entirely** of ASCII
   digits with `:id`, and every segment that is a canonical UUID
   (`8-4-4-4-12` hex digits) with `:uuid` — partial matches such as `v2` or
   `app.123.js` are left alone;
3. dropping one trailing `/` unless the path is exactly `/`.

`GET /api/users/42/orders?page=2` → `GET /api/users/:id/orders`.

## 4. Output: `OUT_DIR/summary.json`

```json
{
  "files": ["access-edge.log", "access.log", "access.log.1"],
  "total_requests": 1234,
  "malformed_lines": 7,
  "status_classes": {"1xx": 0, "2xx": 1100, "3xx": 60, "4xx": 50, "5xx": 24},
  "endpoints": {
    "GET /api/users/:id": {"count": 300, "errors": 4, "error_rate": 0.0133, "p50_ms": 81, "p95_ms": 412}
  },
  "top_ips": [{"ip": "10.0.0.1", "count": 99}]
}
```

* `files` — basenames of the input files, sorted ascending (plain string order).
* `total_requests` — number of valid records.
* `malformed_lines` — number of malformed lines (ignored lines excluded).
* `status_classes` — counts of valid records per status class; all five keys
  `1xx`…`5xx` are always present.
* `endpoints` — one entry per endpoint key: `count`; `errors` = records with
  status ≥ 500; `error_rate` = `errors / count` rounded to 4 decimals;
  `p50_ms` / `p95_ms` = **nearest-rank** percentiles of the normalised
  latencies (sort ascending, take the element at 1-based rank
  `ceil(p/100 × count)`).
* `top_ips` — the five client IPs with the most valid records, ordered by count
  descending, ties broken by IP ascending as a **plain string** (so
  `10.0.0.10` sorts before `10.0.0.9`).

JSON whitespace and key order are not significant.
