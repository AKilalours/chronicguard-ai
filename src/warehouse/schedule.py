"""The daily job in Dagster.

    export DAGSTER_HOME=$PWD/dagster_home
    dagster dev -m src.warehouse.schedule                  # web page on http://localhost:3000, runs the 06:00 schedule
    python -m src.warehouse.schedule                       # one run now: the next simulated day
    python -m src.warehouse.schedule --calendar            # the day that belongs to today's date, from an empty start
    python -m src.warehouse.schedule --day 2026-10-20 --fault 3      # break it on purpose
    python -m src.warehouse.schedule --release "A. Lee"    # run the day again: the unusual number of rows is real
"""

# no "from __future__ import annotations": Dagster reads the real types of the arguments below
import argparse
import json
import os
from datetime import date
from pathlib import Path

from dagster import (Config, DagsterInstance, DefaultScheduleStatus, Definitions, HookContext, In, Nothing, OpExecutionContext,
                     ScheduleDefinition, failure_hook, in_process_executor, job, op)

from .arrivals import slice_for
from .faults import ALL
from .pipeline import HOME, Pipeline, alert

STEPS = {"receive": "receive", "check_delivery": "check delivery", "load_day": "load", "dbt_models": "dbt models and tests",
         "role_files": "role files"}


class RunConfig(Config):
    day: str = ""                   # empty: the next day not loaded yet
    by_calendar: bool = False
    released_by: str = ""           # who confirmed that an unusual number of rows is real
    fault: int = 0                  # number of a planted fault, to see an alert


def pipeline() -> Pipeline:
    return Pipeline(Path(os.environ.get("CHRONICGUARD_PIPELINE", HOME)))


def current() -> tuple[Pipeline, date]:
    """The pipeline and the day this run is about, as noted by the first step."""
    p = pipeline()
    return p, date.fromisoformat(json.loads((p.home / "run.json").read_text())["day"])


@op
def receive(context: OpExecutionContext, config: RunConfig) -> None:
    p = pipeline()
    day = date.fromisoformat(config.day) if config.day else slice_for(date.today()) if config.by_calendar else p.next_day()
    if config.day or config.by_calendar or day is None or not p.db.exists():
        if day is None:
            context.log.info("All simulated days are loaded. Starting again from the first.")
        p.start(*([day] if config.day or config.by_calendar else []))
        day = day or p.next_day()
    (p.home / "run.json").write_text(json.dumps({"day": day.isoformat(), "fault": config.fault, "released_by": config.released_by}) + "\n")
    folder = p.receive(day)
    if config.fault:
        name, change = list(ALL.items())[config.fault - 1]
        context.log.warning(f"Planted on purpose: {name}")
        change(folder, day, p.arrivals)
    context.log.info(f"Simulated day {day}")


@op(ins={"after": In(Nothing)})
def check_delivery() -> None:
    p, day = current()
    p.inspect(p.home / "delivery", day, json.loads((p.home / "run.json").read_text())["released_by"])


@op(ins={"after": In(Nothing)})
def load_day(context: OpExecutionContext) -> None:
    p, _ = current()
    context.log.info(f"Loaded {p.load(p.home / 'delivery')}")


@op(ins={"after": In(Nothing)})
def dbt_models(context: OpExecutionContext) -> None:
    p, day = current()
    context.log.info(f"dbt tests passed: {p.models(day)['passed']}")


@op(ins={"after": In(Nothing)})
def role_files(context: OpExecutionContext) -> None:
    p, _ = current()
    context.log.info(f"Files rebuilt for {p.publish()}")


@failure_hook
def raise_alert(context: HookContext) -> None:
    """Runs for whichever step failed, so no failure is silent."""
    p = pipeline()
    note = p.home / "run.json"
    day = date.fromisoformat(json.loads(note.read_text())["day"]) if note.exists() else date.today()
    a = alert(p.home, STEPS[context.op.name], day, context.op_exception)
    context.log.error(f"ALERT {json.dumps(a)}")


@job(hooks={raise_alert}, executor_def=in_process_executor)
def daily():
    role_files(dbt_models(load_day(check_delivery(receive()))))


every_morning = ScheduleDefinition(job=daily, cron_schedule="0 6 * * *", execution_timezone="America/New_York",
                                   default_status=DefaultScheduleStatus.RUNNING)
defs = Definitions(jobs=[daily], schedules=[every_morning])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", default="")
    ap.add_argument("--calendar", action="store_true")
    ap.add_argument("--release", default="", metavar="NAME", help="you confirm that an unusual number of rows is real")
    ap.add_argument("--fault", type=int, default=0, choices=range(len(ALL) + 1))
    a = ap.parse_args()
    with DagsterInstance.get() if os.environ.get("DAGSTER_HOME") else DagsterInstance.ephemeral() as instance:
        result = daily.execute_in_process({"ops": {"receive": {"config": {
            "day": a.day, "by_calendar": a.calendar, "fault": a.fault, "released_by": a.release}}}}, instance=instance, raise_on_error=False)
    home = pipeline().home
    summary = json.loads((home / "run.json").read_text()) | {"ok": result.success}
    (home / "run.json").write_text(json.dumps(summary) + "\n")
    print(summary)
    raise SystemExit(0 if result.success else 1)
