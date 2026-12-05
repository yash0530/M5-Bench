# sqlsafebuild

Hardened Python 3.12 stdlib-only parameterized SQLite3 `SELECT` query builder
with strict identifier, JSON-path, LIKE-wildcard, and `ORDER BY` validation.

## Exceptions

All security/validation errors inherit from `SQLSafetyError(ValueError)`:

- `InvalidIdentifierError(SQLSafetyError)`
- `InvalidJSONPathError(SQLSafetyError)`
- `InvalidOrderByError(SQLSafetyError)`

## Data Models

```python
@dataclass(frozen=True)
class TablePolicy:
    table: str
    allowed_columns: frozenset[str]
    allowed_json_paths: Mapping[str, frozenset[str]] = field(default_factory=dict)

@dataclass(frozen=True)
class BuiltQuery:
    sql: str
    params: tuple[Any, ...]
```

## Public API

### `validate_identifier(name: str, *, allowed: Iterable[str] | None = None) -> str`

- Reject non-strings, empty strings, NUL bytes (`\x00`), SQL comment tokens
  (`--`, `/*`, `*/`), and semicolons (`;`) with `InvalidIdentifierError`.
- If `allowed is not None`, require exact membership in `allowed` (else
  `InvalidIdentifierError`).
- If `allowed is None`, require strict identifier syntax
  `^[A-Za-z_][A-Za-z0-9_]{0,63}$` (else `InvalidIdentifierError`).

### `quote_identifier(name: str, *, allowed: Iterable[str] | None = None) -> str`

- Calls `validate_identifier(name, allowed=allowed)`.
- Returns double-quoted SQLite identifier with any embedded `"` escaped as
  `""` (e.g., `f'"{valid.replace(chr(34), chr(34)*2)}"'`).

### `validate_json_path(path: str, *, allowed: Iterable[str] | None = None) -> str`

- Must be a `str` matching
  `^\$(\.[A-Za-z_][A-Za-z0-9_]{0,63}|\[[0-9]{1,6}\]){1,16}$`.
- If `allowed is not None`, must be in `allowed`.
- Otherwise raise `InvalidJSONPathError`.

### `escape_like(term: str, *, escape_char: str = "\\") -> str`

- Reject non-strings, NUL bytes, or `escape_char` of length != 1 (`SQLSafetyError`).
- Escape `escape_char`, `%`, and `_` in that order.

### `SafeSelectBuilder(policy: TablePolicy)`

- Validates `policy.table` and `policy.allowed_columns` at construction.
- `select(columns: Iterable[str]) -> SafeSelectBuilder`: validates each column
  against `policy.allowed_columns` (non-empty).
- `where_eq(column: str, value: Any) -> SafeSelectBuilder`: validates `column`;
  emits `"col" IS NULL` when `value is None`, otherwise `"col" = ?` with bound
  parameter.
- `where_in(column: str, values: Iterable[Any]) -> SafeSelectBuilder`: validates
  `column`; emits `1 = 0` if `values` is empty, otherwise `"col" IN (?, ...)`
  with bound parameters.
- `where_like(column: str, term: str, *, mode: str = "contains") -> SafeSelectBuilder`:
  validates `column` and `mode in {"contains", "prefix", "suffix", "exact"}`;
  escapes `term` with `escape_like` and emits `"col" LIKE ? ESCAPE '\'` with
  the wrapped pattern bound as a parameter.
- `where_json_eq(column: str, json_path: str, value: Any) -> SafeSelectBuilder`:
  validates `column` against `policy.allowed_columns`; if
  `policy.allowed_json_paths` is non-empty, requires `column` to be present in
  `policy.allowed_json_paths` and validates `json_path` against those allowed
  paths; always validates `json_path` via `validate_json_path` and emits
  `json_extract("col", ?) = ?` (or `IS NULL` if `value is None`) with `json_path`
  bound as a parameter.
- `order_by(specs: Iterable[tuple[str, str]]) -> SafeSelectBuilder`: validates
  every `(col, direction)` pair; `col` must pass `validate_identifier` against
  `policy.allowed_columns` (raise `InvalidOrderByError` or
  `InvalidIdentifierError` — note `InvalidOrderByError` for bad direction or
  non-2-tuple, and `InvalidOrderByError` or `InvalidIdentifierError` for invalid
  sort column; specifically, wrapping invalid sort columns/directions in
  `InvalidOrderByError` is clean since both inherit `SQLSafetyError`), and
  `direction` must be a `str` whose exact value (without whitespace) in
  `{"ASC", "DESC"}` case-insensitively (`InvalidOrderByError`).
- `limit(n: int, offset: int = 0) -> SafeSelectBuilder`: validates `n` and
  `offset` are non-bool `int >= 0` (`SQLSafetyError`) and binds both as `?`
  parameters (`LIMIT ? OFFSET ?`).
- `build() -> BuiltQuery`: returns `BuiltQuery(sql, params)`.

### `execute_select(conn: sqlite3.Connection, query: BuiltQuery) -> list[dict[str, Any]]`

Executes `query.sql` with `query.params` via `conn.execute(...)` and returns a
list of `dict` rows.
