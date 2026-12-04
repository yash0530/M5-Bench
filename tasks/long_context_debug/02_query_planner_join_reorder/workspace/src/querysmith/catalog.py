"""Statistics catalog and schema metadata."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .errors import SchemaError
from .types import DataType

_DEFAULT_CATALOG_PATH = Path(__file__).resolve().parents[2] / "specs" / "tpch_mini_catalog.json"


@dataclass(frozen=True)
class ColumnStats:
    name: str
    dtype: DataType
    distinct_count: int
    null_fraction: float = 0.0


@dataclass(frozen=True)
class TableStats:
    name: str
    row_count: int
    columns: dict[str, ColumnStats]

    def qualified_columns(self, alias: str | None = None) -> tuple[str, ...]:
        prefix = alias or self.name
        return tuple(f"{prefix}.{c}" for c in self.columns)


class Catalog:
    """In-memory relational statistics catalog."""

    def __init__(self, tables: dict[str, TableStats] | None = None) -> None:
        self._tables: dict[str, TableStats] = dict(tables or {})

    @classmethod
    def from_json(cls, path: Path | str | None = None) -> "Catalog":
        p = Path(path) if path is not None else _DEFAULT_CATALOG_PATH
        raw = json.loads(p.read_text(encoding="utf-8"))
        tables: dict[str, TableStats] = {}
        for tname, tcfg in raw["tables"].items():
            cols: dict[str, ColumnStats] = {}
            for cname, ccfg in tcfg["columns"].items():
                cols[cname] = ColumnStats(
                    name=cname,
                    dtype=DataType(ccfg["dtype"]),
                    distinct_count=max(1, int(ccfg["distinct_count"])),
                    null_fraction=float(ccfg.get("null_fraction", 0.0)),
                )
            tables[tname] = TableStats(
                name=tname,
                row_count=max(1, int(tcfg["row_count"])),
                columns=cols,
            )
        return cls(tables)

    def register(self, table: TableStats) -> None:
        self._tables[table.name] = table

    def table(self, name: str) -> TableStats:
        if name not in self._tables:
            raise SchemaError(f"unknown table {name!r}")
        return self._tables[name]

    def has_table(self, name: str) -> bool:
        return name in self._tables

    def column_stats(self, table_name: str, col_name: str) -> ColumnStats | None:
        if table_name not in self._tables:
            return None
        bare = col_name.split(".", 1)[-1]
        return self._tables[table_name].columns.get(bare)
