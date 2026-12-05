# ABAC Condition Evaluation Specification (Three-Valued Kleene Logic)

**Status:** Normative  
**Applies to:** `src/aegis_iam/conditions.py`, `specs/condition_operators.json`

## 1. Truth Values

Condition evaluation MUST return `TruthValue` (`TRUE`, `FALSE`, `INDETERMINATE`), never a collapsed Python `bool`.

## 2. Leaf Condition Operators

A leaf condition dictionary has the form `{"op": <operator_name>, "key": <attr_key>, "value": <expected>}` (for `time_window_utc`, `"key"` defaults to `"timestamp_utc"` if omitted; `"value"` is `{"start": int, "end": int}`).

Missing or `None` attribute handling:
- If `key` is absent from `request.attributes` (or its value is `None`), **every** leaf operator MUST return `TruthValue.INDETERMINATE` (except `attr_exists`, which returns `FALSE` when absent and `TRUE` when present).
- Type mismatches (e.g. non-numeric value for `numeric_lte`, malformed IP for `ip_in_cidr`) MUST raise `ConditionEvaluationError` when `"strict_types": true` in `specs/condition_operators.json` — wait: for `ip_in_cidr`, invalid CIDR in policy raises `ConditionEvaluationError`, whereas an invalid/unparseable `source_ip` attribute in the request returns `TruthValue.INDETERMINATE` (fail-safe).

### 2.1 Operator Semantics

- `string_equals`: exact string equality `str(actual) == str(expected)`
- `string_equals_ignore_case`: `str(actual).lower() == str(expected).lower()`
- `numeric_lte`: `float(actual) <= float(expected)` (booleans are NOT valid numbers -> `INDETERMINATE`)
- `numeric_gte`: `float(actual) >= float(expected)`
- `ip_in_cidr`: parse `actual` with `ipaddress.ip_address` and `expected` (single CIDR string or list of CIDR strings) with `ipaddress.ip_network(..., strict=False)`. Must check exact IP version match (`addr.version == net.version`) and `addr in net`. Never use string prefix matching!
- `tag_subset`: `expected` is a dict of required key/value pairs; `actual` must be a mapping containing every key in `expected` with equal values.
- `time_window_utc`: `expected` has `start` and `end` (integers); returns `TRUE` iff `start <= int(actual) <= end` (both inclusive).
- `mfa_age_lte`: `actual` is `mfa_auth_age_sec`; returns `TRUE` iff `request.mfa_verified` is `True` AND `0 <= int(actual) <= int(expected)`. Note: if `request.mfa_verified` is `False`, returns `FALSE` even if `mfa_auth_age_sec` is present!

## 3. Boolean Combinators (Kleene $K_3$)

Composite condition blocks contain `"all_of"`, `"any_of"`, or `"not_of"`:

| Combinator | Rules |
|---|---|
| `not_of(x)` | `TRUE -> FALSE`, `FALSE -> TRUE`, `INDETERMINATE -> INDETERMINATE` |
| `all_of([x1, ...])` | If any `FALSE` -> `FALSE`; else if all `TRUE` -> `TRUE`; else `INDETERMINATE`. Empty list `[]` -> `TRUE`. |
| `any_of([x1, ...])` | If any `TRUE` -> `TRUE`; else if all `FALSE` -> `FALSE`; else `INDETERMINATE`. Empty list `[]` -> `FALSE`. |

Notice why naive Python `bool` fails:
If `source_ip` is missing, `ip_in_cidr` is `INDETERMINATE`. Under `not_of`, Kleene logic keeps it `INDETERMINATE`. Naive 2-valued coercion turns `INDETERMINATE` into `False`, and `not False` becomes `True` — silently satisfying a `not_of` ALLOW rule or flipping a `not_of` DENY rule!

## 4. Statement-Level Resolution of `INDETERMINATE`

When `evaluator.py` evaluates a `PolicyStatement` whose condition returns `TruthValue.INDETERMINATE`:

- **`Effect.ALLOW`**: Treated as **NOT_APPLICABLE** (cannot grant access).
- **`Effect.DENY`**:
  - If `statement.strict_deny` is `True` **OR** `policy_bundle.abac_fail_closed_deny` is `True`: `INDETERMINATE` MUST trigger an **EXPLICIT_DENY** (fail-closed!).
  - Otherwise (non-strict deny with fail-closed disabled): `INDETERMINATE` is treated as **NOT_APPLICABLE**.

## 5. Numeric & IPv4/IPv6 Edge Cases

1. **Boolean rejection in numeric operators**: In Python `isinstance(True, int)` is `True`. `numeric_lte` and `numeric_gte` MUST explicitly reject `bool` values for either `actual` or `expected` (`INDETERMINATE` for `actual` being `bool`, `ConditionEvaluationError` if `expected` is `bool`).
2. **CIDR parsing**:
   - `ip_in_cidr` accepts either a single CIDR string (e.g. `"10.20.0.0/16"`) or a non-empty list/tuple of CIDR strings.
   - Use `ipaddress.ip_network(cidr, strict=False)` for policy CIDRs (raising `ConditionEvaluationError` on invalid CIDR syntax) and `ipaddress.ip_address(actual)` for the request attribute (returning `INDETERMINATE` on invalid IP string in request attributes).
   - IPv4 addresses MUST NOT match IPv6 networks and vice versa (`addr.version == net.version`).
   - Note why string-prefix heuristics fail: `"10.2.0.1"` shares the `"10.2"` prefix with `"10.20.0.0/16"`, and `"192.168.10.5"` vs `"192.168.1.0/24"` or CIDR masks like `/22` cannot be checked via string prefixes.
