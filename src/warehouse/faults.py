"""The planted faults of docs/decisions.md, entries 9 and 13. Each changes one day's delivery in place."""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta
from pathlib import Path

from .arrivals import manifest


def read(folder: Path, table: str) -> list[dict]:
    with open(folder / f"{table}.csv", newline="") as f:
        return list(csv.DictReader(f))


def write(folder: Path, table: str, rows: list[dict], columns: list[str] | None = None) -> None:
    if columns is None:
        with open(folder / f"{table}.csv", newline="") as f:
            columns = next(csv.reader(f))
    with open(folder / f"{table}.csv", "w", newline="") as f:
        w = csv.DictWriter(f, columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def each(table: str, change):
    """Change every row of a table."""
    def fault(folder, day, arrivals):
        rows = read(folder, table)
        for r in rows:
            change(r)
        write(folder, table, rows)
    return fault


def keep(table: str, part):
    """Keep only some rows: part takes the rows and returns those that stay."""
    return lambda folder, day, arrivals: write(folder, table, part(read(folder, table)))


def set_to(column: str, f):
    return lambda r: r.__setitem__(column, f(r[column]) if r[column] else r[column])


def columns(table: str, change):
    def fault(folder, day, arrivals):
        rows = read(folder, table)
        with open(folder / f"{table}.csv", newline="") as f:
            names = next(csv.reader(f))
        new = change(list(names))
        for r in rows:
            r["visit_class"], r["notes"] = r.get("class_code"), "x"
        write(folder, table, rows, new)
    return fault


def swap(names: list[str], a: str, b: str) -> list[str]:
    return [{a: b, b: a}.get(n, n) for n in names]


def five_times(folder, day, arrivals):
    rows = read(folder, "fhir_encounter")
    write(folder, "fhir_encounter", [dict(r, encounter_id=f"{r['encounter_id']}-{i}") for i in range(5) for r in rows])


def unknown_patients(folder, day, arrivals):
    for t in ("fhir_claim", "csv_claim"):
        rows = read(folder, t)
        for r in rows[:3]:
            r["patient_id"] = "not-a-patient"
        write(folder, t, rows)


def half_the_day(folder, day, arrivals):
    """Half the visits, with exactly their claims and lines: what is left is consistent."""
    visits = read(folder, "fhir_encounter")[::2]
    ids = {r["encounter_id"] for r in visits}
    write(folder, "fhir_encounter", visits)
    claims = {r["claim_id"] for r in read(folder, "fhir_claim") if r["encounter_id"] in ids}
    for t in ("fhir_claim", "csv_claim", "csv_claim_line"):
        write(folder, t, [r for r in read(folder, t) if r["claim_id"] in claims])


def shift(hours: int):
    """Every time in the visit and claim files moved by this many hours."""
    def move(r):
        for c in ("started_at", "ended_at", "billed_from", "service_at", "line_at"):
            if r.get(c):
                r[c] = str(datetime.fromisoformat(r[c]) + timedelta(hours=hours))

    def fault(folder, day, arrivals):
        for t in ("fhir_encounter", "fhir_claim", "csv_claim", "csv_claim_line"):
            each(t, move)(folder, day, arrivals)
    return fault


def before_counting(change):
    """The same fault, but the sender counts afterwards, so its own numbers agree with the spoiled files."""
    def fault(folder, day, arrivals):
        change(folder, day, arrivals)
        manifest(folder, day)
    return fault


US_DATE = set_to("received_on", lambda v: f"{v[5:7]}/{v[8:10]}/{v[:4]}")
EXPECTED = {
    "1 delivery never finished": lambda folder, day, a: (folder / "READY").unlink(),
    "2 yesterday's files again": lambda folder, day, a: a.delivery(day - timedelta(days=1), folder),
    "3 claims file only a header": keep("fhir_claim", lambda rows: []),
    "4 visits file only a header": keep("fhir_encounter", lambda rows: []),
    "5 claim lines cut to 10%": keep("csv_claim_line", lambda rows: rows[:len(rows) // 10]),
    "6 five times the visits": five_times,
    "7 column renamed": columns("fhir_encounter", lambda n: ["visit_class" if c == "class_code" else c for c in n]),
    "8 column removed": columns("fhir_claim", lambda n: [c for c in n if c != "payer"]),
    "9 column added": columns("referral", lambda n: [*n, "notes"]),
    "10 two columns swapped": columns("fhir_patient", lambda n: swap(n, "first_name", "last_name")),
    "11 dates in US format": each("referral", US_DATE),
    "12 amounts with a dollar sign": each("csv_claim_line", set_to("amount", lambda v: f"${v}")),
    "13 visit class as words": each("fhir_encounter", set_to("class_code", lambda v: {"AMB": "ambulatory"}.get(v, v))),
    "14 sex as a word": each("fhir_patient", set_to("sex", lambda v: {"M": "male", "F": "female"}[v])),
    "15 claims for unknown patients": unknown_patients,
    "16 same claims twice": keep("fhir_claim", lambda rows: rows + rows[:5]),
    "17 insurer payments zero": each("csv_claim_line", lambda r: r.update(payment="0") if r["method"] == "ECHECK" else None),
    "18 last names missing": each("fhir_patient", lambda r: r.update(last_name="")),
    "19 half the visits and their claims": half_the_day,
    "20 one referral lost": keep("referral", lambda rows: rows[1:]),
    "21 times five hours early": shift(-5),
    "22 one visit lost": keep("fhir_encounter", lambda rows: rows[1:]),
    "23 one claim line lost": keep("csv_claim_line", lambda rows: rows[1:]),
    "24 times five hours late": shift(5),
}
HARD = {
    "25 times one hour early": shift(-1),
    "26 one referral lost before the sender counted": before_counting(keep("referral", lambda rows: rows[1:])),
    "27 times five hours early, sender's counts agree": before_counting(shift(-5)),
}
ALL = EXPECTED | HARD
OLD_DAYS = [date(2026, 10, 1), date(2026, 10, 20), date(2026, 11, 12)]
NEW_DAYS = [date(2026, 9, 16), date(2026, 10, 7), date(2026, 11, 25)]
FAULT_DAYS = OLD_DAYS + NEW_DAYS
