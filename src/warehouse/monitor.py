"""Freshness, row volume and schema drift, checked on a delivery before it is loaded. Findings never contain data values."""

from __future__ import annotations

import csv
import json
import math
import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from statistics import median

from .landing import TABLES

WINDOW, ENOUGH_DAYS, ENOUGH_ROWS = 28, 14, 5
LIMITS = Path(__file__).with_name("volume_limits.json")     # made by volume_limits.py, from earlier days only
FRESH = {"fhir_encounter": "started_at", "fhir_claim": "billed_from"}
VOLUME = {"fhir_encounter": "started_at", "fhir_claim": "billed_from", "csv_claim_line": None, "referral": "received_on"}
DAY, TIME, NUMBER = r"\d{4}-\d\d-\d\d", r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", r"-?\d+(\.\d+)?([eE]-?\d+)?"
SHAPE = {"birth_date": DAY, "patient_dob": DAY, "received_on": DAY, "started_at": TIME, "ended_at": TIME, "billed_from": TIME,
         "service_at": TIME, "line_at": TIME, "message_at": TIME, "admitted_at": TIME, "discharged_at": TIME,
         "total_amount": NUMBER, "amount": NUMBER, "payment": NUMBER, "outstanding": NUMBER}


class CheckFailed(RuntimeError):
    def __init__(self, findings: list[dict]):
        self.findings = findings
        super().__init__("; ".join(f"{f['check']}: {f['table']}: {f['what']}" for f in findings))


def finding(check: str, table: str, what: str) -> dict:
    return {"check": check, "table": table, "what": what}


def header(folder: Path, table: str) -> list[str]:
    with open(folder / f"{table}.csv", newline="") as f:
        return next(csv.reader(f), [])


def schema(folder: Path) -> list[dict]:
    out = []
    for t, (want, _) in TABLES.items():
        got = header(folder, t)
        if got != want:
            gone, new = sorted(set(want) - set(got)), sorted(set(got) - set(want))
            parts = [f"{len(gone)} missing ({', '.join(gone)})"] * bool(gone) + [f"{len(new)} new"] * bool(new)
            out.append(finding("schema drift", t, "columns changed: " + (", ".join(parts) or "same names, other order")))
            continue
        with open(folder / f"{t}.csv", newline="") as f:
            rows = list(csv.DictReader(f))
        for c in want:
            bad = sum(1 for r in rows if r[c] and not re.fullmatch(SHAPE[c], r[c])) if c in SHAPE else 0
            if bad:
                out.append(finding("schema drift", t, f"{bad} of {len(rows)} values in {c} do not look like a "
                                   + {DAY: "date", TIME: "time", NUMBER: "number"}[SHAPE[c]]))
    return out


def freshness(folder: Path, day: date) -> list[dict]:
    if not (folder / "READY").exists():
        return [finding("freshness", "delivery", "not complete: the READY file is missing")]
    out = []
    for t, c in FRESH.items():
        with open(folder / f"{t}.csv", newline="") as f:
            newest = max((r[c][:10] for r in csv.DictReader(f) if r.get(c)), default=None)
        if newest != day.isoformat():
            out.append(finding("freshness", t, f"newest record is from {newest}, expected {day}" if newest and
                               re.fullmatch(DAY, newest) else f"no dated record, expected {day}"))
    return out


def read(folder: Path, table: str) -> list[dict]:
    with open(folder / f"{table}.csv", newline="") as f:
        return list(csv.DictReader(f))


def sender_counts(folder: Path, day: date) -> list[dict]:
    """Compare with what the sender says it sent."""
    from .arrivals import fingerprint
    try:
        m = json.loads((folder / "MANIFEST.json").read_text())
        stated = {t: m["tables"][t] for t in TABLES}
        stated_day, zone = m["day"], m["time_zone"]
        out = []
        for t, s in stated.items():
            rows = read(folder, t)
            if len(rows) != s["records"]:
                out.append(finding("sender's counts", t, f"{len(rows)} records arrived, the sender counted {s['records']}"))
            elif fingerprint(t, rows) != s["ids"]:
                out.append(finding("sender's counts", t, "the number is right but the record IDs are not the ones sent"))
            if t in FRESH:
                other = sum(r[FRESH[t]][:10] != day.isoformat() for r in rows)
                if other != s["not_from_this_day"]:
                    out.append(finding("dates", t, f"{other} of {len(rows)} records are not from {day}, the sender stated "
                                                   f"{s['not_from_this_day']}"))
    except (OSError, ValueError, KeyError, TypeError):
        return [finding("sender's counts", "delivery", "MANIFEST.json is missing or cannot be read")]
    if stated_day != day.isoformat():
        out.append(finding("sender's counts", "delivery", "the manifest is for another day"))
    if zone != "UTC":
        out.append(finding("dates", "delivery", "the manifest does not say that times are UTC"))
    return out


def hour_fit(hours: list[int], past: Counter) -> float:
    """Average log share of these hours among past visits. Lower means the day looks less like the days before."""
    total = sum(past.values()) + 24
    return sum(math.log((past[h] + 1) / total) for h in hours) / len(hours)


def visit_hours(folder: Path, day: date, wh) -> list[dict]:
    hours = [int(r["started_at"][11:13]) for r in read(folder, "fhir_encounter") if r["started_at"]]
    past = Counter(dict(wh.run("SELECT CAST(substr(started_at, 12, 2) AS INTEGER), count(*) FROM raw.fhir_encounter WHERE started_at >= ? "
                               "AND started_at < ? GROUP BY 1", [(day - timedelta(days=WINDOW)).isoformat(), day.isoformat()])))
    if len(hours) < ENOUGH_ROWS or not past:
        return []
    low = json.loads(LIMITS.read_text())["visit_hours_low"]
    return [finding("dates", "fhir_encounter", "the visit hours do not look like the last 28 days")] if hour_fit(hours, past) < low else []


def past_volumes(wh, table: str, day: date) -> list[int]:
    """Rows per day for the last 28 days in the warehouse, days without rows included."""
    start = (day - timedelta(days=WINDOW)).isoformat()
    sql = {"csv_claim_line": "SELECT substr(c.billed_from, 1, 10), count(*) FROM raw.csv_claim_line l JOIN raw.fhir_claim c "
                             "ON c.claim_id = l.claim_id WHERE c.billed_from >= ? AND c.billed_from < ? GROUP BY 1"}
    col = VOLUME[table]
    found = dict(wh.run(sql.get(table) or f"SELECT substr({col}, 1, 10), count(*) FROM raw.{table} "
                                          f"WHERE {col} >= ? AND {col} < ? GROUP BY 1", [start, day.isoformat()]))
    counts = [found.get((day - timedelta(days=i)).isoformat(), 0) for i in range(WINDOW, 0, -1)]
    while counts and counts[0] == 0:                        # a feed that began less than 28 days ago
        counts.pop(0)
    return counts


def volume(folder: Path, day: date, wh) -> list[dict]:
    out, limits = [], json.loads(LIMITS.read_text())["limits"]
    for t in VOLUME:
        past = past_volumes(wh, t, day)
        usual = median(past) if past else 0
        if len(past) < ENOUGH_DAYS or usual < ENOUGH_ROWS:
            continue
        with open(folder / f"{t}.csv", newline="") as f:
            n = sum(1 for _ in csv.reader(f)) - 1
        limit = limits[t]                                   # None: no earlier days to learn from, so only an empty day alarms
        if n == 0 or limit and not limit["low"] * usual <= n <= limit["high"] * usual:
            out.append(finding("row volume", t, f"{n} rows, usually about {usual:g}"))
    return out


def inspect(folder: Path, day: date, wh, volume_is_right: bool = False) -> None:
    """All findings together, so one alert says everything. Columns come first: the others read them.

    volume_is_right: a person has confirmed that the unusual number of rows is real. Nothing else can be waved through."""
    if not (folder / "READY").exists():
        raise CheckFailed(freshness(folder, day))
    found = schema(folder)
    if not any("columns changed" in f["what"] for f in found):
        found += freshness(folder, day) + sender_counts(folder, day) + visit_hours(folder, day, wh) + ([] if volume_is_right else volume(folder, day, wh))
    if found:
        raise CheckFailed(found)
