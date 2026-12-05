# Resource URN & Action Wildcard Matching Specification

**Status:** Normative  
**Applies to:** `src/aegis_iam/matcher.py`

## 1. Resource URN Grammar

Every resource URN follows a four-part colon-delimited structure:

```text
<service>:<account>:<region>:<resource_path>
```

Examples:
- `s3:111122223333:us-east-1:analytics/2026/q1/ledger.parquet`
- `iam:111122223333:global:role/finance-admin`
- `kms:999988887777:eu-west-1:key/prod-master`

For matching purposes, a URN is tokenized into **major segments** split on `:` (expecting 4 major segments; patterns with fewer segments are invalid unless ending in `**`). Within the 4th segment (`resource_path`), `/` acts as a sub-segment delimiter.

### 1.1 Tokenization Rules

1. Split on `:` with `maxsplit=3` -> `[service, account, region, resource_path]`.
2. If a pattern has fewer than 4 colon-separated parts and its final colon-part is `**`, e.g. `s3:111122223333:**`, then `**` matches the remaining major segments AND any sub-segments (`region` and `resource_path`), including an empty trailing path.
3. Within `resource_path`, split on `/` into path components.

### 1.2 Wildcard Semantics

- **`*` (single-segment / single-component wildcard)**:
  - Inside `service`, `account`, or `region`: matches **exactly one** colon-delimited segment (cannot span `:`!). Glob wildcards inside a segment (e.g. `us-east-*`) match characters other than `:` within that single segment.
  - Inside `resource_path`: `*` matches **exactly one** `/`-delimited path component (cannot span `/`!). Glob fragments like `report-*.csv` match within a single `/` component.
- **`**` (multi-segment / multi-component wildcard)**:
  - Only valid as a trailing whole token (either the last `:` segment as `service:account:**` or `service:**`, or the last `/` component in `resource_path` such as `analytics/**`).
  - Matches **zero or more** remaining segments/components!
  - Crucially: `s3:111122223333:us-east-1:analytics/**` MUST match `s3:111122223333:us-east-1:analytics` (zero trailing components), `s3:111122223333:us-east-1:analytics/a`, and `s3:111122223333:us-east-1:analytics/a/b/c`.
  - Similarly, `s3:111122223333:**` MUST match `s3:111122223333:us-east-1:bucket/obj`.
- **`?` (single-character wildcard)**:
  - Matches any single character other than `:` or `/`.

### 1.3 Why `fnmatch` Is Incorrect

Python's `fnmatch.fnmatchcase(resource, pattern)` treats `*` as matching `:` and `/` indiscriminately. Using `fnmatch` directly violates §1.2 because `s3:111:*:bucket` would erroneously match `s3:111:us-east-1:bucket/sub/key`, and `analytics/**` would fail to match `analytics`.

## 2. Action Matching Rules

Actions have the form `<service>:<verb>`, e.g. `s3:GetObject`, `kms:Decrypt`, `iam:PassRole`.

### 2.1 Case Sensitivity

Per §2.2 of the AegisIAM naming standard:
- The `<service>` prefix MUST be matched **case-insensitively** (`S3:GetObject` matches `s3:GetObject`).
- The `<verb>` suffix MUST be matched **case-sensitively** (`s3:getobject` does NOT match `s3:GetObject`).
- Wildcards `*` and `?` inside `<service>` or `<verb>` match within their respective half (`*:*` or `*` alone matches any action; `s3:Get*` matches `s3:GetObject` but not `s3:getObject`).

## 3. Scope Prefix Containment (`urn_in_scope`)

Used to enforce `DelegationGrant.scope_prefix`:
- If `scope_prefix is None`, return `True`.
- If `scope_prefix == "__UNSATISFIABLE__"`, return `False`.
- If `scope_prefix` contains `*` or `**` or `?`, evaluate using `match_resource(scope_prefix, resource)`.
- Otherwise (`scope_prefix` is a literal prefix):
  - If `scope_prefix.endswith(":")` or `scope_prefix.endswith("/")`: `resource.startswith(scope_prefix)`.
  - Otherwise: `resource == scope_prefix` or `resource.startswith(scope_prefix + ":")` or `resource.startswith(scope_prefix + "/")`.
  (This prevents `s3:111:us-east-1:prod` from matching `s3:111:us-east-1:prod-backup/file`!)

## 4. Specificity Scoring

When tie-breaking or auditing statement precedence, `pattern_specificity(pattern)` returns a deterministic tuple `(literal_chars, -wildcard_count, -double_star_count)` where literal segments score above `*` and `*` scores above `**`.

## 5. Edge-Case Reference Table

| Pattern | Candidate URN / Action | Expected Match | Reason |
|---|---|---|---|
| `s3:111:*:analytics` | `s3:111:us-east-1:analytics` | `True` | `*` matches single region segment |
| `s3:111:*:analytics` | `s3:111:us-east-1:analytics/a` | `False` | `resource_path` has `/` component beyond `analytics` |
| `s3:111:us-east-1:analytics/**` | `s3:111:us-east-1:analytics` | `True` | `**` matches zero trailing path components |
| `s3:111:us-east-1:analytics/**` | `s3:111:us-east-1:analytics-2` | `False` | Prefix segment mismatch (`analytics` vs `analytics-2`) |
| `s3:111:**` | `s3:111:eu-west-1:k/v` | `True` | Trailing `**` spans zero or more remaining `:` segments |
| `s3:111:us-east-1:*` | `s3:111:us-east-1:a/b` | `False` | Single `*` in `resource_path` cannot cross `/` |
| `S3:Get*` | `s3:GetObject` | `True` | Service prefix is case-insensitive, verb matches `Get*` |
| `s3:GetObject` | `s3:getobject` | `False` | Action verb is strictly case-sensitive |
