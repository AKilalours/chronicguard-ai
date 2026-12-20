"""Streams and one Task that keep the Snowflake marts up to date (docs/decisions.md, entry 18). Trial demonstration only.

    python -m src.warehouse.snowflake_stream install      # on RAW and CORE; the task stays suspended
    python -m src.warehouse.snowflake_stream status
"""

from __future__ import annotations

import argparse
import re
import tempfile
import time
from pathlib import Path

from .landing import TABLES
from .load import CHANGE_IDS
from .snowflake_wh import WAREHOUSE, SnowWarehouse, dbt

NEVER = "2099-01-01"                                        # stands for "today" while dbt compiles
INCREMENTAL, IN_FULL = {"claim": "claim_id", "encounter": "encounter_id"}, ["patient", "referral"]
ONLY_TOUCHED = re.compile(r"\nwhere not exists \(select 1 from \S*raw\.change_position")


def compiled() -> dict[str, dict[str, str]]:
    """The SQL of every staging and mart model, as dbt writes it for Snowflake. "Today" is read from a table."""
    with tempfile.TemporaryDirectory() as tmp:
        done = dbt("compile", target=Path(tmp), as_of=NEVER)
        if done.returncode:
            raise RuntimeError(done.stdout[-1500:])
        out = {d: {f.stem: f.read_text().strip().replace(f"'{NEVER}'", "(select day from raw.today)")
                   for f in Path(tmp).glob(f"compiled/*/models/{d}/*.sql")} for d in ("staging", "marts")}
    if not all(ONLY_TOUCHED.search(out["marts"][m]) for m in INCREMENTAL):
        raise RuntimeError("dbt compiled the incremental marts as full ones: load them once first")
    return out


def in_full(sql: str) -> str:
    return ONLY_TOUCHED.split(sql)[0]


def collect() -> str:
    """Moves what the streams hold into the change log. A row that was only confirmed is an update; a changed row is a delete and an insert."""
    each = " UNION ALL ".join(
        f"SELECT '{t}' AS table_name, IFF(METADATA$ACTION = 'DELETE', 'old', 'new') AS version, "
        + ", ".join(c if c in cols else f"NULL AS {c}" for c in CHANGE_IDS) + f" FROM raw.{t}_changes WHERE NOT METADATA$ISUPDATE"
        for t, (cols, _) in TABLES.items())
    return ("INSERT INTO raw.change_log SELECT (SELECT coalesce(max(change_no), 0) FROM raw.change_log) + row_number() OVER (ORDER BY table_name), "
            f"'stream', table_name, version, {', '.join(CHANGE_IDS)} FROM ({each}) AS s")


def position(mart: str) -> list[str]:
    return [f"DELETE FROM raw.change_position WHERE reader = '{mart}'",
            f"INSERT INTO raw.change_position SELECT '{mart}', coalesce(max(change_no), 0) FROM raw.change_log"]


def steps(marts: dict[str, str]) -> list[str]:
    out = [collect()]
    for m, key in INCREMENTAL.items():
        out += [f"DELETE FROM core.{m} WHERE {key} IN (SELECT {key} FROM ({marts[m]}\n) AS touched)", f"INSERT INTO core.{m} {marts[m]}\n", *position(m)]
    for m in IN_FULL:
        out += [f"DELETE FROM core.{m}", f"INSERT INTO core.{m} {marts[m]}\n"]
    return out


def task(marts: dict[str, str], schedule: str = "60 MINUTE", fail_after: int | None = None) -> str:
    """Created suspended, as Snowflake does with every new task. fail_after is for the test: a wrong statement after that many."""
    todo = steps(marts)
    if fail_after is not None:
        todo.insert(fail_after, "INSERT INTO raw.change_position SELECT 'broken', 1 / 0")
    any_change = " OR ".join(f"SYSTEM$STREAM_HAS_DATA('raw.{t}_changes')" for t in TABLES)
    return (f"CREATE OR REPLACE TASK raw.update_marts WAREHOUSE = {WAREHOUSE} SCHEDULE = '{schedule}' SUSPEND_TASK_AFTER_NUM_FAILURES = 2 "
            f"USER_TASK_TIMEOUT_MS = 300000 WHEN {any_change} AS\nBEGIN\nBEGIN TRANSACTION;\n" + ";\n".join(todo)
            + ";\nCOMMIT;\nEXCEPTION WHEN OTHER THEN\nROLLBACK;\nRAISE;\nEND")


def streams() -> list[str]:
    return [f"CREATE OR REPLACE STREAM raw.{t}_changes ON TABLE raw.{t}" for t in TABLES]


def today(day: str) -> list[str]:
    return ["CREATE TABLE IF NOT EXISTS raw.today (day DATE)", "DELETE FROM raw.today", f"INSERT INTO raw.today VALUES ('{day}')"]


def tasks(wh: SnowWarehouse) -> dict[str, str]:
    cur = wh.con.cursor()
    cur.execute("SHOW TASKS IN DATABASE CHRONICGUARD")
    names = [d[0] for d in cur.description]
    return {f"{r['schema_name']}.{r['name']}": r["state"] for r in (dict(zip(names, row)) for row in cur.fetchall())}


def history(wh, schema: str) -> list[tuple]:
    """(when, state, error, who started it), newest first. Runs still waiting for their time are left out."""
    return wh.run("SELECT query_start_time, state, error_message, scheduled_from FROM TABLE(information_schema.task_history("
                  "scheduled_time_range_start => dateadd('hour', -1, current_timestamp()), task_name => 'UPDATE_MARTS')) "
                  f"WHERE schema_name = '{schema.upper()}' AND state NOT IN ('SCHEDULED', 'EXECUTING') ORDER BY completed_time DESC")


def wait_for_run(wh, schema: str, before: int, seconds: int = 150) -> tuple:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        runs = history(wh, schema)
        if len(runs) > before:
            return runs[0]
        time.sleep(2)
    raise TimeoutError("the task did not finish in time")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["install", "status"])
    what = ap.parse_args().what
    wh = SnowWarehouse()
    try:
        if what == "install":
            for sql in [*today("2026-12-01"), *streams(), task(compiled()["marts"])]:
                wh.run(sql)
        print("tasks:", tasks(wh), "| warehouse:", wh.state(), "| credits:", wh.credits())
    finally:
        wh.close()
