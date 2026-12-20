"""Everything checked on a read referral: what is missing, the NPI and the diagnosis codes."""

from __future__ import annotations

from . import icd10, normalize
from .invent import FIELDS
from .npi import Registry

NAMES = {"patient_name": "patient name", "patient_dob": "date of birth", "referring_npi": "referring NPI",
         "diagnosis_codes": "diagnosis code", "requested_service": "requested service",
         "insurance_id": "insurance member ID", "payer": "insurance company", "signature_present": "signature"}


def run(values: dict, registry: Registry) -> dict:
    missing = [f for f in FIELDS if normalize.key(f, values.get(f)) in (None, False)]
    npi = registry.check(values.get("referring_npi"))
    codes = [icd10.check(c) for c in values.get("diagnosis_codes") or []]
    problems = []
    if npi["status"] in ("invalid", "not_found"):
        problems.append({"field": "referring_npi", "problem": f"NPI {npi['npi']}: {npi['why']}"})
    problems += [{"field": "diagnosis_codes", "problem": f"code {c['code']}: {c['why']}"}
                 for c in codes if c["status"] != "valid"]
    return {"missing": missing, "npi": npi, "codes": codes, "problems": problems,
            "complete": not missing and not problems and npi["status"] == "registered"}
