"""sqlsafebuild: Hardened stdlib-only parameterized SQLite3 query builder."""

from .builder import (
    BuiltQuery,
    InvalidIdentifierError,
    InvalidJSONPathError,
    InvalidOrderByError,
    SafeSelectBuilder,
    SQLSafetyError,
    TablePolicy,
    escape_like,
    execute_select,
    quote_identifier,
    validate_identifier,
    validate_json_path,
)

__all__ = [
    "SQLSafetyError",
    "InvalidIdentifierError",
    "InvalidJSONPathError",
    "InvalidOrderByError",
    "TablePolicy",
    "BuiltQuery",
    "validate_identifier",
    "quote_identifier",
    "validate_json_path",
    "escape_like",
    "SafeSelectBuilder",
    "execute_select",
]
