"""Make the 1,000 Synthea patients: FHIR R4 bundles and CSV files.

    python -m src.warehouse.synthea          # needs Java 17 or newer; downloads 200 MB once, writes about 1 GB

The version, its checksum, the seeds, the end date and the time zone are fixed here. Two runs of 20 patients, started in
different time zones, gave the same patients, encounters, claims and coverage periods. Claim lines are not fully
repeatable: Synthea gives some of them other IDs and payment methods each time. So load one generated set, and do not load
claim lines of a second run on top of it.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
import urllib.request
from pathlib import Path

EHR = Path(__file__).resolve().parents[2] / "data" / "ehr"
RAW, SAMPLE = EHR / "raw", EHR / "sample"
JAR = EHR / "synthea-4.0.0.jar"
URL = "https://github.com/synthetichealth/synthea/releases/download/v4.0.0/synthea-with-dependencies.jar"
SHA256 = "ed43c20ad40ba5c3bc724503a5af032715fe3c491620b766148e7c2361e6ecc1"
SEED, TODAY, YEARS, STATE = "20261219", "20261201", 3, "New York"


def jar() -> Path:
    if not JAR.exists():
        EHR.mkdir(parents=True, exist_ok=True)
        tmp = JAR.with_suffix(".part")
        urllib.request.urlretrieve(URL, tmp)
        tmp.replace(JAR)
    if hashlib.sha256(JAR.read_bytes()).hexdigest() != SHA256:
        raise SystemExit(f"{JAR.name} does not match its checksum: delete it and run again")
    return JAR


def generate(patients: int = 1000, out: Path = RAW) -> None:
    subprocess.run(["java", "-Xmx6g", "-Duser.timezone=UTC", "-jar", str(jar()), "-p", str(patients), "-s", SEED, "-cs", SEED, "-r", TODAY, "-e", TODAY,
                    f"--exporter.baseDirectory={out}/", f"--exporter.years_of_history={YEARS}",
                    "--exporter.fhir.export=true", "--exporter.csv.export=true",
                    "--exporter.hospital.fhir.export=false", "--exporter.practitioner.fhir.export=false",
                    "--generate.only_alive_patients=true", STATE], check=True, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    generate(int(sys.argv[1]) if len(sys.argv) > 1 else 1000)
    print(len(list((RAW / "fhir").glob("*.json"))), "patient bundles in", RAW)
