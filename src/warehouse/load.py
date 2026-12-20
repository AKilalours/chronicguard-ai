"""Load the landing files into the warehouse. Only new and changed rows are written (docs/decisions.md, entry 15).

    python -m src.warehouse.load

Raw tables are text, as received; types are given in the dbt staging models. The SQL here is kept to what both DuckDB
(the default) and Snowflake accept. Only reading a file differs, and that is in the adapter.
"""

from __future__ import annotations

import csv
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from .landing import LANDING, TABLES
from .synthea import EHR

FILE = Path(os.environ.get("CHRONICGUARD_DB", EHR / "warehouse.duckdb"))


CHANGE_IDS = ["patient_id", "encounter_id", "claim_id", "payer_id"]       # what the marts need to find the rows to update


class LoadRefused(ValueError):
    """The batch is not fit to load. The message names tables and counts, never values."""


class DuckWarehouse:
    """The default warehouse: one local file."""

    name = "duckdb"
    change_log = True                                       # on Snowflake, streams do this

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
        out.append(f"CREATE TABLE IF NOT EXISTS raw.{t} ({cols}, batch_id VARCHAR, loaded_at TIMESTAMP, "
                   "delivered_on VARCHAR)")
        out.append(f"ALTER TABLE raw.{t} ADD COLUMN IF NOT EXISTS delivered_on VARCHAR")       # a file made before entry 15
    out.append("CREATE TABLE IF NOT EXISTS raw.load_log (batch_id VARCHAR, table_name VARCHAR, rows_in_file INTEGER, "
               "rows_new INTEGER, rows_before INTEGER, rows_after INTEGER, loaded_at TIMESTAMP)")
    out.append("CREATE TABLE IF NOT EXISTS raw.change_log (change_no BIGINT, batch_id VARCHAR, table_name VARCHAR, version VARCHAR, "
               + ", ".join(f"{c} VARCHAR" for c in CHANGE_IDS) + ")")
    out.append("CREATE TABLE IF NOT EXISTS raw.change_position (reader VARCHAR, change_no BIGINT)")
    return out


def changes(table: str) -> str:
    """The staged rows that are new or different, as a temporary table. A row from a newer delivery is left alone."""
    columns, key = TABLES[table]
    differs = " OR ".join(f"r.{c} IS DISTINCT FROM s.{c}" for c in columns)
    return (f"CREATE OR REPLACE TEMPORARY TABLE fresh_{table} AS SELECT s.*, r.{key[0]} IS NULL AS is_new FROM stage_{table} AS s "
            f"LEFT JOIN raw.{table} AS r ON {_same(key, 'r')} "
            f"WHERE r.{key[0]} IS NULL OR (({differs}) AND coalesce(r.delivered_on, '') <= ?)")


def _same(key: list[str], other: str) -> str:
    return " AND ".join(f"{other}.{k} = s.{k}" for k in key)


def confirm(table: str) -> str:
    """Rows delivered again without a change: remember the newer day, so that a file from in between cannot overwrite them."""
    return (f"UPDATE raw.{table} SET delivered_on = ? FROM stage_{table} AS s WHERE {_same(TABLES[table][1], f'raw.{table}')} "
            f"AND coalesce(raw.{table}.delivered_on, '') < ?")


def write(table: str) -> list[str]:
    """Note the old and new version in the change log, then replace the rows."""
    columns, key = TABLES[table]
    ids = ", ".join(f"{{0}}.{c}" if c in columns else "NULL" for c in CHANGE_IDS)
    note = ("INSERT INTO raw.change_log SELECT (SELECT coalesce(max(change_no), 0) FROM raw.change_log) + row_number() OVER (ORDER BY s.{2}), "
            f"?, '{table}', '{{1}}', {ids} FROM ")
    cols = ", ".join(columns)
    return [note.format("r", "old", key[0]) + f"raw.{table} AS r JOIN fresh_{table} AS s ON {_same(key, 'r')}",
            note.format("s", "new", key[0]) + f"fresh_{table} AS s",
            f"DELETE FROM raw.{table} USING fresh_{table} AS s WHERE {_same(key, f'raw.{table}')}",
            f"INSERT INTO raw.{table} ({cols}, batch_id, loaded_at, delivered_on) SELECT {cols}, ?, ?, ? FROM fresh_{table}"]


def load(wh, landing: Path = LANDING) -> dict[str, dict]:
    """One transaction for all tables: either the whole batch is in, or none of it."""
    if not (landing / "READY").exists():
        raise FileNotFoundError("the landing folder is not complete: run python -m src.warehouse.landing first")
    batch, out = uuid.uuid4().hex[:12], {}
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)      # UTC, like every time in the warehouse
    sent = landing / "MANIFEST.json"
    day = json.loads(sent.read_text())["day"] if sent.exists() else ""        # a full export has no day and counts as oldest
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
    for t in TABLES:                                        # before BEGIN: on Snowflake, creating a table ends a transaction
        wh.run(changes(t), [day])
    wh.run("BEGIN")
    try:
        for t in TABLES:
            size = lambda: wh.run(f"SELECT count(*) FROM raw.{t}")[0][0]         # noqa: B023, E731
            before = size()
            n = wh.run(f"SELECT count(*) FROM stage_{t}")[0][0]
            fresh, new = wh.run(f"SELECT count(*), count(CASE WHEN is_new THEN 1 END) FROM fresh_{t}")[0]
            if fresh:
                old, now_, remove, add = write(t)
                if wh.change_log:
                    wh.run(old, [batch])
                    wh.run(now_, [batch])
                wh.run(remove)
                wh.run(add, [batch, now, day])
            wh.run(confirm(t), [day, day])
            after = size()
            if after - before != new:
                raise LoadRefused(f"{t}: {new} new rows expected, {after - before} added")
            out[t] = {"in_file": n, "new": new, "changed": fresh - new, "before": before, "after": after}
            wh.run("INSERT INTO raw.load_log VALUES (?, ?, ?, ?, ?, ?, ?)",
                   [batch, t, n, after - before, before, after, now])
        wh.run("COMMIT")
    except Exception:
        wh.run("ROLLBACK")
        raise
    return out


if __name__ == "__main__":
    for name, r in load(DuckWarehouse()).items():
        print(f"{name:<16}{r['in_file']:>9,} in file {r['new']:>9,} new {r['changed']:>9,} changed {r['after']:>9,} in warehouse")
