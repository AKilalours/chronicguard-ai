"""Check an ingestion against the source files: the pass rule of docs/decisions.md, entry 6.

    python -m src.warehouse.check_ingestion --report results/ingestion.json

Source files are counted and read here with code of its own, not with the parsers being checked.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import landing
from .load import DuckWarehouse, load
from .synthea import EHR, RAW, SAMPLE

HIDDEN = {"SSN": r"\d{3}-\d\d-\d{4}", "DRIVERS": r"S\d{8}", "PASSPORT": r"X\d{6,9}X?"}


def table(source: Path, name: str) -> list[dict]:
    p = source / "csv" / f"{name}.csv"
    with (open(p, newline="") if p.exists() else gzip.open(f"{p}.gz", "rt", newline="")) as f:
        return list(csv.DictReader(f))


def source_counts(source: Path) -> dict[str, int]:
    kinds: Counter = Counter()
    for p in (source / "fhir").iterdir():
        text = (gzip.decompress(p.read_bytes()) if p.suffix == ".gz" else p.read_bytes()).decode()
        # every entry starts with its resource; a claim inside another resource is not an entry
        kinds.update(re.findall(r'"resource"\s*:\s*\{\s*"resourceType"\s*:\s*"(\w+)"', text))
    adt = sum(p.read_bytes().count(b"MSH|") for p in (EHR / "adt").glob("*.hl7"))
    return {"fhir_patient": kinds["Patient"], "fhir_encounter": kinds["Encounter"], "fhir_claim": kinds["Claim"],
            "csv_claim": len(table(source, "claims")), "csv_claim_line": len(table(source, "claims_transactions")),
            "csv_coverage": len(table(source, "payer_transitions")), "csv_payer": len(table(source, "payers")),
            "adt_event": adt}


def when(s: str) -> str:
    return s.replace("T", " ").rstrip("Z")


def compare(wh, source: Path) -> dict:
    """FHIR rows in the warehouse against the CSV files, record by record."""
    payer = {r["Id"]: r["NAME"] for r in table(source, "payers")} | {"0": "NO_INSURANCE"}    # decision 6
    pairs = {
        "patients": ("SELECT patient_id, birth_date, sex FROM raw.fhir_patient", ["birth_date", "sex"],
                     {r["Id"]: (r["BIRTHDATE"], r["GENDER"]) for r in table(source, "patients")}),
        "encounters": ("SELECT encounter_id, patient_id, started_at, ended_at, type_code FROM raw.fhir_encounter",
                       ["patient", "start", "end", "type_code"],
                       {r["Id"]: (r["PATIENT"], when(r["START"]), when(r["STOP"]), r["CODE"])
                        for r in table(source, "encounters")}),
        "claims": ("SELECT claim_id, patient_id, encounter_id, billed_from, payer FROM raw.fhir_claim",
                   ["patient", "encounter", "time", "payer"],
                   {r["Id"]: (r["PATIENTID"], r["APPOINTMENTID"], when(r["SERVICEDATE"]),
                              payer.get(r["PRIMARYPATIENTINSURANCEID"])) for r in table(source, "claims")})}
    out = {}
    for name, (sql, fields, other) in pairs.items():
        ours = {r[0]: r[1:] for r in wh.run(sql)}
        both = ours.keys() & other.keys()
        differ = {f: [(i, ours[i][n], other[i][n]) for i in sorted(both) if ours[i][n] != other[i][n]]
                  for n, f in enumerate(fields)}
        out[name] = {"only_in_fhir": len(ours.keys() - other.keys()), "only_in_csv": len(other.keys() - ours.keys()),
                     "in_both": len(both), "differences": {f: len(d) for f, d in differ.items()},
                     "examples": {f: d[:3] for f, d in differ.items() if d}}
    return out


def content_hash(wh) -> str:
    h = hashlib.sha256()
    for t, (columns, key) in sorted(landing.TABLES.items()):
        for r in wh.run(f"SELECT {', '.join(columns)} FROM raw.{t} ORDER BY {', '.join(key)}"):
            h.update(repr(r).encode())
    return h.hexdigest()


def hidden_found(wh, source: Path) -> dict[str, int]:
    """How many of the source's SSNs, licences and passport numbers appear anywhere in the warehouse."""
    people = table(source, "patients")
    text = [" ".join(str(v) for v in r if v) for t, (columns, _) in landing.TABLES.items()
            for r in wh.run(f"SELECT {', '.join(columns)} FROM raw.{t}")]
    out = {}
    for column, shape in HIDDEN.items():
        secret = {r[column] for r in people if r[column]}
        if not all(re.fullmatch(shape, s) for s in secret):
            raise ValueError(f"{column} has a shape this search does not know")
        seen = {m for line in text for m in re.findall(shape, line)}
        out[column.lower()] = {"in_source": len(secret), "in_warehouse": len(secret & seen)}
    return out


def check(source: Path, folder: Path, db: Path | str) -> dict:
    landing.write(source, folder)
    wh = DuckWarehouse(db)
    load(wh, folder)
    rows = lambda: {t: wh.run(f"SELECT count(*) FROM raw.{t}")[0][0] for t in landing.TABLES}       # noqa: E731
    first, first_hash = rows(), content_hash(wh)
    again = load(wh, folder)
    want, parity, hidden = source_counts(source), compare(wh, source), hidden_found(wh, source)
    result = {
        "measured": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "warehouse": wh.name, "rows": first,
        "source_counts": want, "parity": parity, "dropped_identifiers": hidden,
        "passed": {
            "1 nothing lost": all(first[t] == n for t, n in want.items()),
            "2 two sources agree": all(not (p["only_in_fhir"] or p["only_in_csv"] or any(p["differences"].values()))
                                       for p in parity.values()),
            "3 loading twice changes nothing": rows() == first and content_hash(wh) == first_hash
                                               and not any(r["new"] for r in again.values()),
            "4 no dropped identifier": not any(h["in_warehouse"] for h in hidden.values())}}
    wh.close()
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", action="store_true")
    ap.add_argument("--report", type=Path)
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        report = check(SAMPLE if args.sample else RAW, Path(tmp) / "landing", Path(tmp) / "check.duckdb")
    text = json.dumps(report, indent=1) + "\n"
    print(text)
    if args.report:
        args.report.write_text(text)
    raise SystemExit(0 if all(report["passed"].values()) else 1)
