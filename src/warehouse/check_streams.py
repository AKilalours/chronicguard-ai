"""Do the Streams and the Task give the same marts as a full rebuild, and as DuckDB? The test of docs/decisions.md, entry 18.

    python -m src.warehouse.check_streams --report results/snowflake_incremental.json       # trial account needed, about five minutes

Each scenario has its own trial schemas, deleted at the end. Five run side by side.
"""

from __future__ import annotations

import argparse
import functools
import json
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import load as loader
from . import snowflake_stream as stream
from .check_incremental import MARTS, Trial, corrections, every_day_twice, good, late
from .check_snowflake import plain
from .landing import LANDING, TABLES
from .load import CHANGE_IDS
from .snowflake_wh import DATABASE, SnowWarehouse

FIRST = date(2026, 11, 12)
IDS = ", ".join(CHANGE_IDS)


class Both(Trial):
    """Every delivery goes to DuckDB and to Snowflake."""

    def __init__(self, home: Path, landing: Path, first: date, prefix: str, sql: dict):
        self.snow, self.sql, self.schema, self.runs = None, sql, f"{prefix}raw", []
        super().__init__(home, landing, first)
        wh = SnowWarehouse(prefix)
        loader.load(wh, self.p.arrivals.history(first, home / "snow"))
        wh.run("CREATE SCHEMA IF NOT EXISTS staging")
        for s in stream.today(str(first - timedelta(days=1))):
            wh.run(s)
        for name, q in sql["staging"].items():
            wh.run(f"CREATE OR REPLACE VIEW staging.{name} AS {q}")
        for m in MARTS:
            wh.run(f"CREATE OR REPLACE TABLE core.{m} AS {stream.in_full(sql['marts'][m])}")
        for s in [x for m in stream.INCREMENTAL for x in stream.position(m)] + stream.streams() + [stream.task(sql["marts"])]:
            wh.run(s)
        self.snow = wh

    def load(self, folder: Path) -> dict:
        duck = super().load(folder)
        r = loader.load(self.snow, folder)
        snow = {k: sum(x[k] for x in r.values()) for k in ("in_file", "new", "changed")}
        if snow != duck:
            raise RuntimeError(f"the two engines wrote different numbers of rows: {duck} and {snow}")
        return snow

    def run_task(self) -> str:
        before = len(stream.history(self.snow, self.schema))
        self.snow.run("EXECUTE TASK raw.update_marts")
        _, state, error, _ = stream.wait_for_run(self.snow, self.schema, before)
        self.runs.append(state)
        self.error = error
        return state

    def models(self, day: date, *only: str) -> None:
        super().models(day, *only)
        if self.snow:
            for s in stream.today(str(day)):
                self.snow.run(s)
            if self.run_task() == "FAILED":
                raise RuntimeError(self.error)

    def state_of(self, tables: list[str]) -> dict:
        return {t: self.snow.run(f"SELECT count(*), hash_agg(*) FROM {t}")[0] for t in tables}

    def not_rebuilt(self) -> dict[str, int]:
        """Rows that differ between the marts and a full rebuild on Snowflake."""
        out = {}
        for m in MARTS:
            a, b = f"SELECT hash(*) AS h FROM core.{m}", f"SELECT hash(*) AS h FROM ({stream.in_full(self.sql['marts'][m])}\n) AS f"
            out[m] = int(self.snow.run(f"SELECT coalesce(sum(abs(n)), 0) FROM (SELECT h, sum(x) AS n FROM (SELECT h, 1 AS x FROM ({a}) AS l UNION ALL "
                                       f"SELECT h, -1 FROM ({b}) AS r) AS u GROUP BY h) AS d")[0][0])
        return out

    def not_as_duckdb(self) -> dict[str, int]:
        out = {}
        for m in MARTS:
            cols = ", ".join(r[0] for r in self.ask(f"SELECT column_name FROM information_schema.columns WHERE table_schema = 'marts' "
                                                    f"AND table_name = '{m}' ORDER BY ordinal_position"))
            a, b = (Counter(tuple(map(plain, r)) for r in q(f"SELECT {cols} FROM {s}.{m}")) for q, s in ((self.ask, "marts"), (self.snow.run, "core")))
            out[m] = sum(((a - b) + (b - a)).values())
        return out

    def changes_differ(self) -> int:
        """Changed rows that only the streams or only DuckDB's change log reported, since the start of the trial."""
        base = self.ask("SELECT min(batch_id) FROM raw.change_log WHERE change_no = 1")[0][0]
        a = Counter(self.ask(f"SELECT table_name, version, {IDS} FROM raw.change_log WHERE batch_id <> '{base}'"))
        b = Counter(self.snow.run(f"SELECT table_name, version, {IDS} FROM raw.change_log"))
        return sum(((a - b) + (b - a)).values())

    def compare(self, what: str, day: date, wrote: dict) -> None:
        full, duck = self.not_rebuilt(), self.not_as_duckdb()
        self.steps.append({"step": what, "day": str(day), "wrote": wrote, "task": self.runs[-1] if self.runs else None,
                           "differences": {f"{m} and a full rebuild": n for m, n in full.items()} | {f"{m} and DuckDB": n for m, n in duck.items()}
                           | {"changed rows and DuckDB": self.changes_differ()}})

    def again(self, what: str, day: date, folder: Path) -> None:
        raw, marts = [f"raw.{t}" for t in (*TABLES, "change_log")], [f"core.{m}" for m in MARTS]
        before = self.state_of(raw), self.state_of(marts)
        wrote = self.load(folder)
        self.models(day)
        self.steps.append({"step": what, "day": str(day), "wrote": wrote, "task": self.runs[-1], "raw_unchanged": self.state_of(raw) == before[0],
                           "differences": {"marts changed": int(self.state_of(marts) != before[1])} | {f"{m} and DuckDB": n for m, n in
                                                                                                  self.not_as_duckdb().items()}})


def fails_then_by_itself(t: Both, first: date) -> None:
    """A task that breaks between the two marts; then the right one; then one run started by the schedule."""
    raw, marts = ["raw.change_log", "raw.change_position"], [f"core.{m}" for m in MARTS]
    wrote = t.load(t.p.receive(first))
    super(Both, t).models(first)
    for s in stream.today(str(first)):
        t.snow.run(s)
    before = t.state_of(raw + marts)
    t.snow.run(stream.task(t.sql["marts"], fail_after=5))
    state = t.run_task()
    t.steps.append({"step": "the task fails between the two marts", "day": str(first), "task": state, "died": state == "FAILED" and "zero" in t.error,
                    "differences": {"tables changed": int(t.state_of(raw + marts) != before)}})
    t.snow.run(stream.task(t.sql["marts"], schedule="1 MINUTE"))
    t.run_task()
    t.compare("the right task after the failed one", first, wrote)
    day = first + timedelta(days=1)
    wrote = t.load(t.p.receive(day))
    super(Both, t).models(day)
    for s in stream.today(str(day)):
        t.snow.run(s)
    seen = len(stream.history(t.snow, t.schema))
    t.snow.run("ALTER TASK raw.update_marts RESUME")
    try:
        _, state, _, started_by = stream.wait_for_run(t.snow, t.schema, seen)
    finally:
        t.snow.run("ALTER TASK raw.update_marts SUSPEND")
    t.runs.append(state)
    t.compare("a run started by the schedule", day, wrote)
    t.steps[-1]["died"] = state == "SUCCEEDED" and started_by == "SCHEDULE"


def control(t: Both, first: date) -> None:
    wrote = t.load(t.p.receive(first))
    for s in (stream.collect(), "DELETE FROM raw.change_log"):
        t.snow.run(s)
    t.models(first)
    t.compare("streams emptied", first, wrote)


SCENARIOS = {"each day twice": every_day_twice, "late records": late, "corrections 1 to 3 and an old file": functools.partial(corrections, part=slice(3)),
             "corrections 4 to 6 and an old file": functools.partial(corrections, part=slice(3, 6)),
             "a failed task, and the schedule": fails_then_by_itself, "control": control}


def run(name: str, landing: Path, sql: dict) -> list[dict]:
    prefix = f"trial{list(SCENARIOS).index(name)}_"
    with tempfile.TemporaryDirectory() as tmp:
        try:
            t = Both(Path(tmp), landing, FIRST, prefix, sql)
            SCENARIOS[name](t, FIRST)
            return t.steps
        finally:
            wh = SnowWarehouse()
            for s in ("raw", "staging", "core"):
                wh.run(f"DROP SCHEMA IF EXISTS {DATABASE}.{prefix}{s}")
            wh.close()


def check(names: list[str] | None = None) -> dict:
    wh, names = SnowWarehouse(), names or list(SCENARIOS)
    before, sql = wh.credits(), stream.compiled()
    with ProcessPoolExecutor(5) as pool:
        got = dict(zip(names, pool.map(run, names, [LANDING] * len(names), [sql] * len(names))))
    steps = {n: s for n, s in got.items() if n != "control"}
    flat = [x for s in steps.values() for x in s]
    tasks = stream.tasks(wh)
    again = [x for x in flat if "raw_unchanged" in x]
    out = {"measured": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "engine": "snowflake, 30-day trial", "patients": 1000,
           "steps": len(flat), "steps_good": sum(map(good, flat)), "repeated_deliveries": len(again),
           "task_runs": dict(Counter(x["task"] for x in flat)), "repeats_where_the_task_had_nothing_to_do": sum(x["task"] == "SKIPPED" for x in again),
           "control_differences": sum(got["control"][0]["differences"].values()) if "control" in got else None,
           "tasks_at_the_end": tasks, "credits_counted": {"before": before, "after": wh.credits()}, "detail": got,
           "passed": {"1 to 4 every step": all(map(good, flat)),
                      "5 the control fails": "control" in got and any(v for k, v in got["control"][0]["differences"].items() if "rebuild" in k),
                      "6 no task running": not any(s != "suspended" for s in tasks.values())}}
    wh.close()
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", type=Path)
    ap.add_argument("--only", help="one scenario by name, for trying the code")
    a = ap.parse_args()
    r = check([a.only] if a.only else None)
    if a.report:
        a.report.write_text(json.dumps(r, indent=1) + "\n")
    print(json.dumps(r, indent=1))
    raise SystemExit(0 if all(r["passed"].values()) else 1)
