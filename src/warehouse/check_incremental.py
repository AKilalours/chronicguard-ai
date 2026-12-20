"""Does loading only what is new give the same marts as building everything again? The test of docs/decisions.md, entry 15.

    python -m src.warehouse.check_incremental --report results/incremental.json      # about two minutes

Each scenario has its own warehouse. Five run side by side.
"""

from __future__ import annotations

import argparse
import functools
import json
import multiprocessing
import os
import shutil
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import load as loader
from .arrivals import Arrivals, manifest
from .check_dbt import dbt
from .faults import read, write
from .landing import LANDING, TABLES
from .load import DuckWarehouse
from .pipeline import Pipeline

MARTS = ["patient", "encounter", "claim", "referral"]


class Trial:
    """A warehouse with everything from before the first day, and the list of what was checked."""

    def __init__(self, home: Path, landing: Path, first: date):
        self.p, self.home, self.steps = Pipeline(home / "run", Arrivals(landing)), home, []
        self.p.start(first)
        self.models(first - timedelta(days=1))

    def models(self, day: date, *only: str) -> None:
        done = dbt("run", self.p.db, self.p.home / "dbt", day.isoformat(), fresh=False, extra=only)
        if done.returncode:
            raise RuntimeError(done.stdout[-1500:])

    def ask(self, sql: str) -> list[tuple]:
        wh = DuckWarehouse(self.p.db)
        try:
            return wh.run(sql)
        finally:
            wh.close()

    def load(self, folder: Path) -> dict:
        wh = DuckWarehouse(self.p.db)
        try:
            r = loader.load(wh, folder)
        finally:
            wh.close()
        return {k: sum(x[k] for x in r.values()) for k in ("in_file", "new", "changed")}

    def raw(self) -> list:
        return [self.ask(f"SELECT count(*), sum(hash(t)) FROM raw.{t} AS t")[0] for t in (*TABLES, "change_log")]

    def copy(self, name: str) -> Path:
        return Path(shutil.copy(self.p.db, self.home / name))

    def differences(self, other: Path) -> dict[str, int]:
        """Rows in one warehouse's marts and not in the other's, both ways, doubles included."""
        self_db = DuckWarehouse(self.p.db)
        try:
            self_db.run(f"ATTACH '{other}' AS other (READ_ONLY)")
            return {t: self_db.run(f"SELECT (SELECT count(*) FROM (SELECT * FROM marts.{t} EXCEPT ALL SELECT * FROM other.marts.{t})) + "
                                   f"(SELECT count(*) FROM (SELECT * FROM other.marts.{t} EXCEPT ALL SELECT * FROM marts.{t}))")[0][0]
                    for t in MARTS}
        finally:
            self_db.close()

    def compare(self, what: str, day: date, wrote: dict) -> None:
        """Against a full rebuild from the same raw tables."""
        full = self.copy("full.duckdb")
        done = dbt("run", full, self.p.home / "dbt", day.isoformat(), fresh=False, extra=("--full-refresh",))
        if done.returncode:
            raise RuntimeError(done.stdout[-1500:])
        self.steps.append({"step": what, "day": str(day), "wrote": wrote, "differences": self.differences(full)})

    def day(self, what: str, day: date, change=None) -> Path:
        folder = self.p.receive(day)
        if change:
            change(folder)
            manifest(folder, day)
        self.p.inspect(folder, day, "test of late and corrected records" if change else "")
        wrote = self.load(folder)
        self.models(day)
        self.compare(what, day, wrote)
        return folder

    def again(self, what: str, day: date, folder: Path) -> None:
        """The same files once more: nothing may be written anywhere, and the marts stay as they are."""
        before, raw = self.copy("before.duckdb"), self.raw()
        wrote = self.load(folder)
        self.models(day)
        self.steps.append({"step": what, "day": str(day), "wrote": wrote, "raw_unchanged": self.raw() == raw,
                           "differences": self.differences(before)})


def normal_days(t: Trial, first: date) -> None:
    for i in range(10):
        t.day("a normal day", first + timedelta(days=i))


def every_day_twice(t: Trial, first: date) -> None:
    for i in range(3):
        day = first + timedelta(days=i)
        t.again("the same day again", day, t.day("a normal day", day))


def _killed_while_loading(db: Path, folder: Path) -> None:
    real = loader.write

    def stop(table):
        if table == "csv_claim_line":                       # patients, visits and claims are already written
            os._exit(9)
        return real(table)
    loader.write = stop
    loader.load(DuckWarehouse(db), folder)


def crashes(t: Trial, first: date) -> None:
    folder, raw = t.p.receive(first), t.raw()
    job = multiprocessing.get_context("spawn").Process(target=_killed_while_loading, args=(t.p.db, folder))
    job.start()
    job.join()
    t.steps.append({"step": "killed while loading", "day": str(first), "died": job.exitcode == 9, "raw_unchanged": t.raw() == raw,
                    "differences": {}})
    t.day("the day again after being killed while loading", first)
    for i, (what, only) in enumerate((("stopped after loading", None), ("stopped between the two marts", "claim")), 1):
        day = first + timedelta(days=i)
        folder = t.p.receive(day)
        t.load(folder)
        if only:
            t.models(day, "--select", only)
        wrote = t.load(folder)
        t.models(day)
        t.compare(f"the day again after it {what}", day, wrote)


def late(t: Trial, first: date) -> None:
    held: dict[str, list[dict]] = {}

    def hold(folder: Path) -> None:
        visits = {r["encounter_id"] for r in read(folder, "fhir_encounter")[:3]}
        claims = {r["claim_id"] for r in read(folder, "fhir_claim") if r["encounter_id"] in visits}
        for table, key, ids in (("fhir_encounter", "encounter_id", visits), ("fhir_claim", "claim_id", claims),
                                ("csv_claim", "claim_id", claims), ("csv_claim_line", "claim_id", claims)):
            rows = read(folder, table)
            held[table] = [r for r in rows if r[key] in ids]
            write(folder, table, [r for r in rows if r[key] not in ids])
        people = {r["patient_id"]: r for r in read(folder, "fhir_patient")}
        held["fhir_patient"] = [people[p] for p in {r["patient_id"] for r in held["fhir_encounter"]}]

    def add(folder: Path) -> None:
        for table, rows in held.items():
            have = read(folder, table)
            seen = {tuple(r[k] for k in TABLES[table][1]) for r in have}
            write(folder, table, have + [r for r in rows if tuple(r[k] for k in TABLES[table][1]) not in seen])
    t.day("three visits held back", first, hold)
    t.day("a normal day", first + timedelta(days=1))
    t.day("a normal day", first + timedelta(days=2))
    folder = t.day("the three visits arrive", first + timedelta(days=3), add)
    t.again("the late delivery again", first + timedelta(days=3), folder)


def corrections(t: Trial, first: date, part: slice) -> None:
    """Each correction arrives with a later day. Then the old file is run again."""
    old = t.home / "old_file"
    shutil.copytree(t.day("a normal day", first), old)
    claims = {r["claim_id"]: r for r in read(old, "fhir_claim")}
    bills = {r["claim_id"]: r for r in read(old, "csv_claim")}
    payers = read(old, "csv_payer")
    insured = {p["payer_id"] for p in payers if p["payer_kind"] != "NO_INSURANCE"}
    paid = next(b for b in bills.values() if b["payer_id"] in insured)
    line = next(r for r in read(old, "csv_claim_line") if r["line_type"] == "CHARGE")
    visit = read(old, "fhir_encounter")[0]
    moved = next(c for c in claims.values() if c["encounter_id"] and t.ask(
        f"SELECT count(*) FROM raw.fhir_encounter WHERE patient_id = '{c['patient_id']}'")[0][0] > 1)
    target = t.ask(f"SELECT min(encounter_id) FROM raw.fhir_encounter WHERE patient_id = '{moved['patient_id']}' "
                   f"AND encounter_id <> '{moved['encounter_id']}'")[0][0]
    person = next(r for r in read(old, "fhir_patient") if r["patient_id"] == visit["patient_id"])
    used = t.ask("SELECT payer_id FROM marts.claim WHERE payer_id IS NOT NULL GROUP BY 1 ORDER BY count(*) DESC LIMIT 1")[0][0]
    payer = next(p for p in payers if p["payer_id"] == used)
    todo = [("an amount and its balance", {"csv_claim_line": [line | {"amount": f"{float(line['amount']) + 10:.2f}"}],
                                           "csv_claim": [(b := bills[line["claim_id"]]) | {"outstanding": f"{float(b['outstanding'] or 0) + 10:.2f}"}]}),
            ("the payer of a claim", {"csv_claim": [paid | {"payer_id": min(insured - {paid["payer_id"]})}]}),
            ("a claim moved to another visit", {"fhir_claim": [moved | {"encounter_id": target}],
                                                "csv_claim": [bills[moved["claim_id"]] | {"encounter_id": target}]}),
            ("a birth date, now the day of a visit", {"fhir_patient": [person | {"birth_date": visit["started_at"][:10]}]}),
            ("a renamed payer", {"csv_payer": [payer | {"payer_name": payer["payer_name"] + " (new)"}]}),
            ("one claim line", {"csv_claim_line": [line | {"amount": f"{float(line['amount']) + 20:.2f}"}]})][part]
    for i, (what, new) in enumerate(todo, 1):
        def correct(folder: Path, new=new) -> None:
            for table, rows in new.items():
                ids = {tuple(r[k] for k in TABLES[table][1]) for r in rows}
                write(folder, table, [r for r in read(folder, table) if tuple(r[k] for k in TABLES[table][1]) not in ids] + rows)
        before = t.copy("before.duckdb")
        day = first + timedelta(days=i)
        folder = t.day("corrected: " + what, day, correct)
        t.steps[-1]["mart_rows_that_changed"] = sum(t.differences(before).values())
        t.again("the corrected delivery again", day, folder)
    t.again("the old file again after the corrections", first + timedelta(days=len(todo)), old)


def control(t: Trial, first: date) -> None:
    """Without the change log the marts must come out wrong, and the comparison must see it."""
    wrote = t.load(t.p.receive(first))
    wh = DuckWarehouse(t.p.db)
    wh.run("DELETE FROM raw.change_log")
    wh.close()
    t.models(first)
    t.compare("change log emptied", first, wrote)


SCENARIOS = {"normal days": (normal_days, date(2026, 9, 2)), "each day twice": (every_day_twice, date(2026, 10, 5)),
             "crashes": (crashes, date(2026, 10, 20)), "late records": (late, date(2026, 11, 12)),
             "corrections 1 to 3 and an old file": (functools.partial(corrections, part=slice(3)), date(2026, 11, 12)),
             "corrections 4 to 6 and an old file": (functools.partial(corrections, part=slice(3, 6)), date(2026, 11, 12)), "control": (control, date(2026, 11, 12))}


def run(name: str, landing: Path, start: date | None = None) -> list[dict]:
    what, first = SCENARIOS[name]
    first = start or first
    with tempfile.TemporaryDirectory() as tmp:
        t = Trial(Path(tmp), landing, first)
        what(t, first)
        return t.steps


def good(step: dict) -> bool:
    repeated = "raw_unchanged" in step
    nothing = not repeated or step["raw_unchanged"] and not any(step.get("wrote", {}).get(k) for k in ("new", "changed"))
    return nothing and not any(step["differences"].values()) and step.get("died", True)


def check(landing: Path = LANDING, names: list[str] | None = None) -> dict:
    names, began = names or list(SCENARIOS), time.monotonic()
    with ProcessPoolExecutor(5) as pool:
        got = dict(zip(names, pool.map(run, names, [landing] * len(names))))
    real = {n: s for n, s in got.items() if n != "control"}
    return {"measured": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "seconds": round(time.monotonic() - began),
            "steps": sum(map(len, real.values())), "steps_right": sum(good(x) for s in real.values() for x in s),
            "repeats": sum("wrote" in x and "raw_unchanged" in x for s in real.values() for x in s),
            "rows_added_by_repeats": sum(x["wrote"]["new"] + x["wrote"]["changed"] for s in real.values() for x in s if "wrote" in x and "raw_unchanged" in x),
            "passed": {"same as a full rebuild, and repeats add nothing": all(good(x) for s in real.values() for x in s),
                       "the comparison can fail": all(any(x["differences"].values()) for x in got.get("control", []))}, "detail": got}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", type=Path)
    a = ap.parse_args()
    r = check()
    if a.report:
        a.report.write_text(json.dumps(r, indent=1) + "\n")
    print(json.dumps({k: v for k, v in r.items() if k != "detail"}, indent=1))
    raise SystemExit(0 if all(r["passed"].values()) else 1)
