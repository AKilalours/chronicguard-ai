"""Read every source once and write one tidy CSV per table into a landing folder, ready for any warehouse.

    python -m src.warehouse.landing                 # the 1,000 patients in data/ehr/raw
    python -m src.warehouse.landing --sample        # the 25 committed patients in data/ehr/sample
"""

from __future__ import annotations

import argparse
import csv
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from . import claims_csv, fhir, hl7v2, referral_feed
from .synthea import EHR, RAW, SAMPLE

LANDING = EHR / "landing"
# table -> (columns, key). The key says what makes a record the same record when it arrives again.
TABLES: dict[str, tuple[list[str], list[str]]] = {
    "fhir_patient": (fhir.PATIENT, ["patient_id"]),
    "fhir_encounter": (fhir.ENCOUNTER, ["encounter_id"]),
    "fhir_claim": (fhir.CLAIM, ["claim_id"]),
    **{t: (list(c), {"csv_claim": ["claim_id"], "csv_claim_line": ["line_id"], "csv_payer": ["payer_id"],
                     "csv_coverage": ["patient_id", "started_at"]}[t]) for t, c in claims_csv.FILES.values()},
    "adt_event": (hl7v2.COLUMNS, ["event_id"]),
    "referral": (referral_feed.COLUMNS, ["referral_id"]),
}


def _bundle(path: Path) -> list[tuple[str, dict]]:
    return list(fhir.rows(path))


def write(source: Path, out: Path = LANDING, workers: int = 4) -> dict[str, int]:
    """Returns rows written per table. Stops on the first record it cannot read: a partial landing is never loaded."""
    out.mkdir(parents=True, exist_ok=True)
    (out / "READY").unlink(missing_ok=True)
    files = {t: open(out / f"{t}.csv", "w", newline="") for t in TABLES}
    writers = {t: csv.DictWriter(f, TABLES[t][0]) for t, f in files.items()}
    count = dict.fromkeys(TABLES, 0)
    patients, coverage, payers = {}, [], {}

    def put(table: str, row: dict) -> None:
        writers[table].writerow(row)
        count[table] += 1

    try:
        for w in writers.values():
            w.writeheader()
        bundles = sorted([*(source / "fhir").glob("*.json"), *(source / "fhir").glob("*.json.gz")])
        if not bundles:
            raise FileNotFoundError(f"no FHIR bundles in {source / 'fhir'}")
        with ProcessPoolExecutor(workers) as pool:
            for rows in pool.map(_bundle, bundles, chunksize=8):
                for table, row in rows:
                    put(table, row)
                    if table == "fhir_patient":
                        patients[row["patient_id"]] = row
        for table, row in claims_csv.rows(source / "csv"):
            put(table, row)
            if table == "csv_coverage":
                coverage.append(row)
            elif table == "csv_payer":
                payers[row["payer_id"]] = row["payer_name"]
        for path in sorted((EHR / "adt").glob("*.hl7")):
            put("adt_event", hl7v2.row(path.read_bytes().decode("utf-8", "replace")))
        for c in coverage:
            c["payer_name"] = payers.get(c["payer_id"])
        for row in referral_feed.packets() + referral_feed.simulated(patients, coverage):
            put("referral", row)
    finally:
        for f in files.values():
            f.close()
    (out / "READY").write_text("complete\n")
    return count


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", action="store_true")
    for t, n in write(SAMPLE if ap.parse_args().sample else RAW).items():
        print(f"{t:<16}{n:>9,}")
