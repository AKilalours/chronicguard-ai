"""Synthea's claims files to rows: claims, claim lines, coverage periods with member IDs, payers."""

from __future__ import annotations

import csv
import gzip
from pathlib import Path
from typing import Iterator

from .fhir import utc

# our column -> column in the file; times are turned into the same UTC form as the FHIR rows
FILES = {
    "claims.csv": ("csv_claim", {"claim_id": "Id", "patient_id": "PATIENTID", "encounter_id": "APPOINTMENTID",
                                 "payer_id": "PRIMARYPATIENTINSURANCEID", "service_at": "SERVICEDATE",
                                 "diagnosis_1": "DIAGNOSIS1", "status": "STATUS1", "outstanding": "OUTSTANDING1"}),
    "claims_transactions.csv": ("csv_claim_line", {
        "line_id": "ID", "claim_id": "CLAIMID", "patient_id": "PATIENTID", "line_type": "TYPE", "amount": "AMOUNT",
        "payment": "PAYMENTS", "procedure_code": "PROCEDURECODE", "method": "METHOD", "line_at": "FROMDATE"}),
    "payer_transitions.csv": ("csv_coverage", {"patient_id": "PATIENT", "member_id": "MEMBERID", "payer_id": "PAYER",
                                               "started_at": "START_DATE", "ended_at": "END_DATE",
                                               "ownership": "PLAN_OWNERSHIP"}),
    "payers.csv": ("csv_payer", {"payer_id": "Id", "payer_name": "NAME", "payer_kind": "OWNERSHIP"}),
}
TIMES = {"service_at", "line_at", "started_at", "ended_at"}


def open_csv(folder: Path, name: str):
    plain = folder / name
    return open(plain, newline="") if plain.exists() else gzip.open(folder / f"{name}.gz", "rt", newline="")


def rows(folder: Path) -> Iterator[tuple[str, dict]]:
    for name, (table, columns) in FILES.items():
        with open_csv(folder, name) as f:
            reader = csv.DictReader(f)
            absent = set(columns.values()) - set(reader.fieldnames or [])
            if absent:
                raise ValueError(f"{name} has no column {', '.join(sorted(absent))}")
            for r in reader:
                yield table, {k: (utc(r[c]) if k in TIMES else r[c] or None) for k, c in columns.items()}
