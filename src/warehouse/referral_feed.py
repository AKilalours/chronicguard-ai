"""Referral records for the warehouse, from two sources, both invented.

- fax_packet: the 300 packets of the referral intake work, with the values a person would confirm from the page (not what
  a reader guessed). Their patients are not in Synthea, so they have no EHR patient.
- simulated: 600 referrals for Synthea patients, with missing items and wrong codes planted the same way. These have no
  fax behind them.

Both go through the same checks as the app. The registry is not called: the practices come from the saved registry list.
"""

from __future__ import annotations

import json
import random
from datetime import date, timedelta

from src.referrals import checks, generate, prior_auth
from src.referrals.invent import BAD_CODES, FIELDS, SERVICES, luhn_ok, practices

COLUMNS = ["referral_id", "source", "ehr_patient_id", "patient_name", "patient_dob", "insurance_id", "payer",
           "referring_npi", "referring_practice", "diagnosis_codes", "requested_service", "signature_present",
           "received_on", "missing_items", "npi_status", "wrong_codes", "prior_auth", "is_complete"]
SEED, SIMULATED = 61226, 600
KNOWN = {p["npi"] for p in practices("dev") + practices("heldout")}


class SavedRegistry:
    """The registry's answers, from the list collected for the packets."""

    def check(self, npi):
        if not npi:
            return {"npi": None, "status": "missing", "why": "no NPI"}
        status = "invalid" if not luhn_ok(npi) else "registered" if npi in KNOWN else "not_found"
        return {"npi": npi, "status": status, "why": status}


def _row(rid: str, source: str, ehr_id: str | None, values: dict, practice: str, received: str) -> dict:
    c = checks.run(values, SavedRegistry())
    return {"referral_id": rid, "source": source, "ehr_patient_id": ehr_id, "patient_name": values["patient_name"],
            "patient_dob": values["patient_dob"], "insurance_id": values["insurance_id"], "payer": values["payer"],
            "referring_npi": values["referring_npi"], "referring_practice": practice,
            "diagnosis_codes": ",".join(values["diagnosis_codes"] or []) or None,
            "requested_service": values["requested_service"],
            "signature_present": str(bool(values["signature_present"])).lower(), "received_on": received,
            "missing_items": ",".join(c["missing"]) or None, "npi_status": c["npi"]["status"],
            "wrong_codes": ",".join(x["code"] for x in c["codes"] if x["status"] != "valid") or None,
            "prior_auth": prior_auth.check(values["requested_service"])["result"],
            "is_complete": str(c["complete"]).lower()}


def packets() -> list[dict]:
    return [_row(p.packet_id, "fax_packet", None, p.values, p.practice["name"], p.referral_date)
            for split in ("dev", "heldout") for p in generate.plan(split)]


def simulated(patients: dict[str, dict], coverage: list[dict], count: int = SIMULATED,
              planted: dict | None = None) -> list[dict]:
    """Referrals for insured Synthea patients. coverage rows need payer_name. planted, if given, is filled with what was done
    to each referral and the coverage it is based on, for scoring."""
    rng = random.Random(SEED)
    insured: dict[str, list[dict]] = {}
    for c in coverage:
        if c["member_id"] and c["patient_id"] in patients:
            insured.setdefault(c["patient_id"], []).append(c)
    ids, offices, out = sorted(insured), practices("dev") + practices("heldout"), []
    for n in range(1, count + 1 if ids else 1):
        pid = rng.choice(ids)
        p, office = patients[pid], rng.choice(offices)
        received = date(2026, 9, 1) + timedelta(days=rng.randrange(91))
        cover = max((c for c in insured[pid] if c["started_at"][:10] <= received.isoformat()),
                    key=lambda c: c["started_at"], default=insured[pid][0])
        service, codes = rng.choice(SERVICES)
        v = {"patient_name": f"{p['first_name']} {p['last_name']}", "patient_dob": p["birth_date"],
             "insurance_id": cover["member_id"], "payer": cover["payer_name"], "referring_npi": office["npi"],
             "diagnosis_codes": rng.sample(codes, rng.randint(1, min(3, len(codes)))), "requested_service": service,
             "signature_present": True}
        wrong, gone = rng.random() < 0.08, []
        if wrong:
            v["diagnosis_codes"][0] = rng.choice(BAD_CODES)
        if rng.random() < 0.30:
            for f in rng.sample([f for f in FIELDS if f != "patient_name"], rng.choices([1, 2], [75, 25])[0]):
                v[f] = False if f == "signature_present" else None
                gone.append(f)
        if planted is not None:
            planted[f"sim-{n:04d}"] = {"missing": gone, "wrong_code": wrong and "diagnosis_codes" not in gone, "cover": cover}
        out.append(_row(f"sim-{n:04d}", "simulated", pid, v, office["name"], received.isoformat()))
    return out


if __name__ == "__main__":
    print(json.dumps(packets()[0], indent=1))
