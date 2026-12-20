"""Load the landing files into the warehouse. Loading the same files twice changes nothing.

    python -m src.warehouse.load

Raw tables are text, as received; types are given in the dbt staging models. The SQL here is kept to what both DuckDB
(the default) and Snowflake accept. Only reading a file differs, and that is in the adapter.
"""

from __future__ import annotations

import csv
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from .landing import LANDING, TABLES
from .synthea import EHR

FILE = Path(os.environ.get("CHRONICGUARD_DB", EHR / "warehouse.duckdb"))


class LoadRefused(ValueError):
    """The batch is not fit to load. The message names tables and counts, never values."""


class DuckWarehouse:
    """The default warehouse: one local file."""

    name = "duckdb"

    def __init__(self, path: Path | str = FILE):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = duckdb.connect(str(path))

    def run(self, sql: str, params=()) -> list[tuple]:
        cur = self.db.execute(sql, list(params))
        return cur.fetchall() if cur.description else []

    def stage(self, table: str, path: Path, columns: list[str]) -> None:
        """The file as a temporary table of text columns. Empty cells are NULL."""
        types = ", ".join(f"'{c}': 'VARCHAR'" for c in columns)
        where = str(path).replace("'", "''")
        self.run(f"CREATE OR REPLACE TEMPORARY TABLE {table} AS SELECT * FROM read_csv('{where}', header = true, "
                 f"delim = ',', quote = '\"', escape = '\"', nullstr = '', columns = {{{types}}})")

    def close(self) -> None:
        self.db.close()


def ddl() -> list[str]:
    out = ["CREATE SCHEMA IF NOT EXISTS raw"]
    for t, (columns, _) in TABLES.items():
        cols = ", ".join(f"{c} VARCHAR" for c in columns)
        out.append(f"CREATE TABLE IF NOT EXISTS raw.{t} ({cols}, batch_id VARCHAR, loaded_at TIMESTAMP)")
    out.append("CREATE TABLE IF NOT EXISTS raw.load_log (batch_id VARCHAR, table_name VARCHAR, rows_in_file INTEGER, "
               "rows_new INTEGER, rows_before INTEGER, rows_after INTEGER, loaded_at TIMESTAMP)")
    return out


def upsert(table: str) -> list[str]:
    """Replace records that arrived again, add the new ones."""
    columns, key = TABLES[table]
    same = " AND ".join(f"raw.{table}.{k} = s.{k}" for k in key)
    cols = ", ".join(columns)
    return [f"DELETE FROM raw.{table} USING stage_{table} AS s WHERE {same}",
            f"INSERT INTO raw.{table} ({cols}, batch_id, loaded_at) SELECT {cols}, ?, ? FROM stage_{table}"]


def load(wh, landing: Path = LANDING) -> dict[str, dict]:
    """One transaction for all tables: either the whole batch is in, or none of it."""
    if not (landing / "READY").exists():
        raise FileNotFoundError("the landing folder is not complete: run python -m src.warehouse.landing first")
    batch, out = uuid.uuid4().hex[:12], {}
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)      # UTC, like every time in the warehouse
    for sql in ddl():
        wh.run(sql)
    for t, (columns, key) in TABLES.items():
        with open(landing / f"{t}.csv", newline="") as f:
            got = next(csv.reader(f))
        if got != columns:
            raise LoadRefused(f"{t}: columns changed, got {got}")
        wh.stage(f"stage_{t}", landing / f"{t}.csv", columns)
        blank = " OR ".join(f"{k} IS NULL" for k in key)
        total, whole = wh.run(f"SELECT (SELECT count(*) FROM stage_{t}), (SELECT count(*) FROM "
                              f"(SELECT DISTINCT {', '.join(key)} FROM stage_{t}) AS k)")[0]
        if total != whole or wh.run(f"SELECT count(*) FROM stage_{t} WHERE {blank}")[0][0]:
            raise LoadRefused(f"{t}: {total - whole} records repeated, or a record without an ID")
    wh.run("BEGIN")
    try:
        for t in TABLES:
            size = lambda: wh.run(f"SELECT count(*) FROM raw.{t}")[0][0]         # noqa: B023, E731
            before = size()
            remove, add = upsert(t)
            wh.run(remove)
            kept = size()
            wh.run(add, [batch, now])
            after = size()
            n = after - kept
            out[t] = {"in_file": n, "new": after - before, "before": before, "after": after}
            wh.run("INSERT INTO raw.load_log VALUES (?, ?, ?, ?, ?, ?, ?)",
                   [batch, t, n, after - before, before, after, now])
        wh.run("COMMIT")
    except Exception:
        wh.run("ROLLBACK")
        raise
    return out


if __name__ == "__main__":
    for name, r in load(DuckWarehouse()).items():
        print(f"{name:<16}{r['in_file']:>9,} in file {r['new']:>9,} new {r['after']:>9,} in warehouse")
