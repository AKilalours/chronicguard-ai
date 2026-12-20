"""Cut the full landing files into history plus one delivery per day, as if the data were still arriving."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

from .landing import LANDING, TABLES

FIRST, LAST = date(2026, 9, 1), date(2026, 11, 30)
DAYS = [FIRST + timedelta(days=i) for i in range((LAST - FIRST).days + 1)]
# the time that says on which day a record arrives; claim lines arrive with their claim, patients with their activity
DATED = {"fhir_encounter": "started_at", "fhir_claim": "billed_from", "csv_claim": "service_at",
         "csv_coverage": "started_at", "referral": "received_on"}


def slice_for(today: date) -> date:
    """The simulated day for a real day, for runs that keep nothing between them."""
    return DAYS[(today - date(2026, 12, 20)).days % len(DAYS)]


def fingerprint(table: str, rows: list[dict]) -> str:
    """One short code for the set of record IDs, whatever their order."""
    key = TABLES[table][1]
    return hashlib.sha256("\n".join(sorted("/".join(r[k] or "" for k in key) for r in rows)).encode()).hexdigest()[:16]


def manifest(folder: Path, day: date) -> None:
    """What a sender would state about its own delivery: counts and fingerprints, made from the files as they are now."""
    tables, old = {}, 0
    for t in TABLES:
        with open(folder / f"{t}.csv", newline="") as f:
            rows = list(csv.DictReader(f))
        tables[t] = {"records": len(rows), "ids": fingerprint(t, rows)}
        if t in ("fhir_encounter", "fhir_claim"):
            tables[t]["not_from_this_day"] = sum(r[DATED[t]][:10] != day.isoformat() for r in rows)
    (folder / "MANIFEST.json").write_text(json.dumps({"day": day.isoformat(), "time_zone": "UTC", "tables": tables}, indent=1) + "\n")


class Arrivals:
    def __init__(self, landing: Path = LANDING):
        if not (landing / "READY").exists():
            raise FileNotFoundError("run python -m src.warehouse.landing first")
        self.rows = {}
        for t in TABLES:
            with open(landing / f"{t}.csv", newline="") as f:
                self.rows[t] = list(csv.DictReader(f))
        claim_day = {r["claim_id"]: r["service_at"][:10] for r in self.rows["csv_claim"]}
        self.day = {t: [r[c][:10] for r in self.rows[t]] for t, c in DATED.items()}
        self.day["csv_claim_line"] = [claim_day[r["claim_id"]] for r in self.rows["csv_claim_line"]]

    def _write(self, out: Path, wanted, history: bool) -> Path:
        out.mkdir(parents=True, exist_ok=True)
        (out / "READY").unlink(missing_ok=True)
        picked = {t: [r for r, d in zip(self.rows[t], days) if wanted(d)] for t, days in self.day.items()}
        active = {r["patient_id"] for t in ("fhir_encounter", "fhir_claim", "csv_coverage") for r in picked[t]}
        active |= {r["ehr_patient_id"] for r in picked["referral"]}
        picked["fhir_patient"] = [r for r in self.rows["fhir_patient"] if r["patient_id"] in active]
        picked["csv_payer"] = self.rows["csv_payer"]
        picked["adt_event"] = self.rows["adt_event"] if history else []
        for t, (columns, _) in TABLES.items():
            with open(out / f"{t}.csv", "w", newline="") as f:
                w = csv.DictWriter(f, columns)
                w.writeheader()
                w.writerows(picked[t])
        (out / "READY").write_text("complete\n")
        return out

    def history(self, before: date, out: Path) -> Path:
        return self._write(out, lambda d: d < before.isoformat(), True)

    def delivery(self, day: date, out: Path) -> Path:
        self._write(out, lambda d: d == day.isoformat(), False)
        manifest(out, day)
        return out
