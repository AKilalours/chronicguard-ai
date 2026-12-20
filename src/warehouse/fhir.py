"""FHIR R4 patient bundles to rows: patients, encounters, claims.

Only the listed fields are taken. Identifiers such as SSN, licence and passport numbers are in the bundles and are left
there. Times are turned into UTC so they can be compared with other sources.
"""

from __future__ import annotations

import gzip
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

PATIENT = ["patient_id", "first_name", "last_name", "birth_date", "sex", "address", "city", "state", "postal_code"]
ENCOUNTER = ["encounter_id", "patient_id", "class_code", "status", "type_code", "type_text", "started_at", "ended_at",
             "organization"]
CLAIM = ["claim_id", "patient_id", "encounter_id", "claim_type", "status", "billed_from", "payer", "total_amount"]


def utc(s: str | None) -> str | None:
    if not s:
        return None
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError(f"time without a zone: {s}")
    return t.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def ref(r: dict | None) -> str | None:
    """The ID in a reference: urn:uuid:X, Patient/X, or Organization?identifier=system|X."""
    s = (r or {}).get("reference")
    return None if not s else s.split("|")[-1].split("/")[-1].removeprefix("urn:uuid:")


def coding(concept: dict | None) -> dict:
    return ((concept or {}).get("coding") or [{}])[0]


def patient(r: dict) -> dict:
    name = next((n for n in r.get("name", []) if n.get("use") == "official"), (r.get("name") or [{}])[0])
    home = (r.get("address") or [{}])[0]
    return {"patient_id": r["id"], "first_name": (name.get("given") or [None])[0], "last_name": name.get("family"),
            "birth_date": r.get("birthDate"), "sex": {"male": "M", "female": "F"}.get(r.get("gender"), "U"),
            "address": " ".join(home.get("line", [])) or None, "city": home.get("city"), "state": home.get("state"),
            "postal_code": home.get("postalCode")}


def encounter(r: dict) -> dict:
    kind, when = coding((r.get("type") or [None])[0]), r.get("period", {})
    return {"encounter_id": r["id"], "patient_id": ref(r["subject"]), "class_code": r["class"]["code"],
            "status": r["status"], "type_code": kind.get("code"), "type_text": kind.get("display"),
            "started_at": utc(when.get("start")), "ended_at": utc(when.get("end")),
            "organization": (r.get("serviceProvider") or {}).get("display")}


def claim(r: dict) -> dict:
    visits = {ref(e) for i in r.get("item", []) for e in i.get("encounter", [])}
    if len(visits) > 1:
        raise ValueError(f"claim {r['id']} names {len(visits)} encounters")
    cover = next((i for i in r.get("insurance", []) if i.get("focal")), {})
    return {"claim_id": r["id"], "patient_id": ref(r["patient"]), "encounter_id": next(iter(visits), None),
            "claim_type": coding(r["type"]).get("code"), "status": r["status"],
            "billed_from": utc(r["billablePeriod"]["start"]), "payer": (cover.get("coverage") or {}).get("display"),
            "total_amount": str(r["total"]["value"]) if "total" in r else None}


TAKE = {"Patient": ("fhir_patient", patient), "Encounter": ("fhir_encounter", encounter), "Claim": ("fhir_claim", claim)}


def rows(path: Path) -> Iterator[tuple[str, dict]]:
    """(table, row) for everything we keep from one bundle."""
    raw = path.read_bytes()
    bundle = json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)
    if bundle.get("resourceType") != "Bundle":
        raise ValueError(f"{path.name} is not a FHIR bundle")
    for e in bundle.get("entry", []):
        if e["resource"]["resourceType"] in TAKE:
            table, make = TAKE[e["resource"]["resourceType"]]
            yield table, make(e["resource"])
