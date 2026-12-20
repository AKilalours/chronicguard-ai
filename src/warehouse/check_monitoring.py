"""Plant every fault on six days, and run all 91 clean days: the pass rule of docs/decisions.md, entry 13.

    python -m src.warehouse.check_monitoring --report results/monitoring.json      # about four minutes

Six parts run side by side, each with its own warehouse.
"""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .arrivals import DAYS, Arrivals
from .faults import ALL, EXPECTED, FAULT_DAYS, HARD, OLD_DAYS
from .landing import LANDING
from .pipeline import Pipeline

PARTS = 6


def clean_days(landing: Path, days: list[date]) -> list[dict]:
    """Consecutive days, each loaded on top of the one before."""
    with tempfile.TemporaryDirectory() as tmp:
        p = Pipeline(Path(tmp), Arrivals(landing))
        p.start(days[0])
        return [{"day": str(d), "alert": p.run(d)} for d in days]


def planted(landing: Path, day: date, names: list[str]) -> list[dict]:
    """Each fault meets the same healthy warehouse of the day before."""
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        healthy = Pipeline(Path(tmp) / "healthy", Arrivals(landing))
        healthy.start(day)
        healthy.models(day - timedelta(days=1))
        healthy.publish()
        for name in names:
            shutil.copytree(healthy.home, Path(tmp) / "run")
            p = Pipeline(Path(tmp) / "run", healthy.arrivals)
            before = (p.home / "roles" / "analyst_maple.duckdb").read_bytes()
            a = p.run(day, ALL[name])
            out.append({"fault": name, "day": str(day), "caught": a is not None, "step": a and a["step"],
                        "checks": sorted({f["check"] for f in a["findings"]}) if a else [],
                        "findings": a["findings"][:3] if a else [],
                        "analyst_file_unchanged": before == (p.home / "roles" / "analyst_maple.duckdb").read_bytes()})
            shutil.rmtree(p.home)
    return out


def check(landing: Path = LANDING, days: list[date] = DAYS, fault_days: list[date] = FAULT_DAYS) -> dict:
    size = -(-len(days) // PARTS)
    names = list(ALL)
    with ProcessPoolExecutor(PARTS) as pool:
        faults = [pool.submit(planted, landing, d, names[i::2]) for d in fault_days for i in range(2)]
        clean = [pool.submit(clean_days, landing, days[i:i + size]) for i in range(0, len(days), size)]
        runs, quiet = [r for f in faults for r in f.result()], [r for f in clean for r in f.result()]
    old = {str(d) for d in OLD_DAYS}

    def count(name: str, days: set[str]) -> str:
        found = [r["caught"] for r in runs if r["fault"] == name and r["day"] in days]
        return f"{sum(found)} of {len(found)}"
    every = {str(d) for d in fault_days}
    tally = {n: {"all days": count(n, every), "old days": count(n, every & old), "new days": count(n, every - old)} for n in names}
    alarms = [r for r in quiet if r["alert"]]
    missed = [r for r in runs if r["fault"] in EXPECTED and not r["caught"]]
    return {"measured": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "clean_days": len(quiet), "false_alarms": len(alarms),
            "false_alarm_detail": alarms, "caught": {n: tally[n] for n in EXPECTED},
            "expected_to_be_missed_caught": {n: tally[n] for n in HARD},
            "passed": {"every listed fault caught": not missed, "at most 2 false alarms": len(alarms) <= 2,
                       "analysts keep the last good day": all(r["analyst_file_unchanged"] for r in runs if r["caught"])},
            "detail": runs}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", type=Path)
    a = ap.parse_args()
    r = check()
    if a.report:
        a.report.write_text(json.dumps(r, indent=1) + "\n")
    print(json.dumps({k: v for k, v in r.items() if k != "detail"}, indent=1))
    raise SystemExit(0 if all(r["passed"].values()) else 1)
