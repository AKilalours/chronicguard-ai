"""The steps of one daily run, and the alert when one fails. schedule.py runs them in Dagster."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import check_dbt, governance, monitor
from .arrivals import DAYS, FIRST, Arrivals
from .load import DuckWarehouse, LoadRefused, load
from .synthea import EHR

HOME = EHR / "pipeline"


class Pipeline:
    """Everything a run writes is under one folder: warehouse, deliveries, role files, alerts."""

    def __init__(self, home: Path = HOME, arrivals: Arrivals | None = None):
        self.home, self.db, self._arrivals = home, home / "warehouse.duckdb", arrivals
        home.mkdir(parents=True, exist_ok=True)

    @property
    def arrivals(self) -> Arrivals:
        self._arrivals = self._arrivals or Arrivals()
        return self._arrivals

    def start(self, before: date = FIRST) -> None:
        """A fresh warehouse with everything from before this day."""
        self.db.unlink(missing_ok=True)
        wh = DuckWarehouse(self.db)
        load(wh, self.arrivals.history(before, self.home / "delivery"))
        wh.close()

    def next_day(self) -> date | None:
        """The first simulated day not loaded yet; None after the last."""
        if not self.db.exists():
            return DAYS[0]
        wh = DuckWarehouse(self.db)
        newest = wh.run("SELECT max(substr(started_at, 1, 10)) FROM raw.fhir_encounter")[0][0]
        wh.close()
        day = max(date.fromisoformat(newest) + timedelta(days=1), FIRST)
        return day if day <= DAYS[-1] else None

    # ---- the steps
    def receive(self, day: date) -> Path:
        return self.arrivals.delivery(day, self.home / "delivery")

    def inspect(self, folder: Path, day: date, released_by: str = "") -> None:
        """released_by: who confirmed that an unusual number of rows is real. It is written to the alert log."""
        if released_by:
            if len(released_by.strip()) < 2:
                raise ValueError("a release needs a person's name")
            with open(self.home / "alerts.log", "a") as f:
                f.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "day": day.isoformat(),
                                    "step": "row volume released", "by": released_by}) + "\n")
        wh = DuckWarehouse(self.db)
        try:
            monitor.inspect(folder, day, wh, bool(released_by))
        finally:
            wh.close()

    def load(self, folder: Path) -> dict:
        wh = DuckWarehouse(self.db)
        try:
            return {t: r["in_file"] for t, r in load(wh, folder).items()}
        finally:
            wh.close()

    def models(self, day: date) -> dict:
        done = check_dbt.dbt("build", self.db, self.home / "dbt", day.isoformat(), fresh=False)
        if done.returncode:
            (self.home / "dbt_output.txt").write_text(done.stdout)
            results = json.loads((self.home / "dbt" / "run_results.json").read_text())["results"]
            bad = [r for r in results if r["status"] in ("fail", "error")]
            raise monitor.CheckFailed([monitor.finding(
                "dbt", r["unique_id"].split(".")[2], f"{r['failures']} rows fail" if r["status"] == "fail" else "does not build")
                for r in bad] or [monitor.finding("dbt", "project", "did not run")])
        return {"passed": len(check_dbt.outcomes(self.home / "dbt"))}

    def publish(self) -> list[str]:
        return sorted(governance.build(self.db))

    # ---- one run without a scheduler, as used for the planted faults
    def run(self, day: date, fault=None) -> dict | None:
        """Returns the alert, or None when all went well."""
        step = "receive"
        try:
            folder = self.receive(day)
            if fault:
                fault(folder, day, self.arrivals)
            step = "check delivery"
            self.inspect(folder, day)
            step = "load"
            self.load(folder)
            step = "dbt models and tests"
            self.models(day)
            step = "role files"
            self.publish()
        except Exception as e:
            return alert(self.home, step, day, e)
        return None


def alert(home: Path, step: str, day: date, error: BaseException) -> dict:
    """One log line and a draft of a GitHub issue. Nothing is sent. An unexpected error's text may quote data, so it is left out."""
    findings = error.findings if isinstance(error, monitor.CheckFailed) else \
        [monitor.finding("load refused" if isinstance(error, LoadRefused) else "unexpected error", step, str(error) if isinstance(error, LoadRefused) else type(error).__name__)]
    a = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "day": day.isoformat(), "step": step, "findings": findings}
    with open(home / "alerts.log", "a") as f:
        f.write(json.dumps(a) + "\n")
    lines = "\n".join(f"| {x['check']} | {x['table']} | {x['what']} |" for x in findings[:20])
    more = f"\n\nand {len(findings) - 20} more, in alerts.log" if len(findings) > 20 else ""
    loaded = step not in ("receive", "check delivery", "load")
    drafts = home / "issue_drafts"
    drafts.mkdir(exist_ok=True)
    (drafts / f"{day}.md").write_text(f"""# Pipeline stopped for {day}: {findings[0]['check']} ({findings[0]['table']})

**Draft. Not posted anywhere.** Data is Synthea-generated; this text holds no values from it.

The run stopped at **{step}**. {'The day was loaded, but its tests failed.' if loaded else 'Nothing from this day was loaded.'}
Analysts and ops still see the last good day.

| Check | Where | What |
|---|---|---|
{lines}{more}

**Next step:** look at the delivery in `{(home / 'delivery').name}/`, ask the sender for a corrected file, and run the day again.
If only the row volume was unusual and the sender confirms it, run it with `--release "your name"`.
""")
    return a

