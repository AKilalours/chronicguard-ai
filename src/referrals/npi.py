"""Check an NPI: the check digit first, then the public registry, with answers cached.

Four results: registered; invalid (the check digit is wrong, so it cannot be an NPI); not_found (well formed, but the
registry has no active record); could_not_check (the registry did not answer). A registry that is down is never
reported as an invalid number.

Only the number is sent. Only the name, kind, city, state, specialty and status are kept.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from .invent import DATA, luhn_ok

URL = "https://npiregistry.cms.hhs.gov/api/?version=2.1&number={}"
CACHE = DATA / "cache" / "npi.json"
KEEP = {"registered": 30 * 86400, "not_found": 86400}     # seconds; new numbers appear daily
WAIT = 6


def _call(npi: str) -> dict:
    with urllib.request.urlopen(URL.format(npi), timeout=WAIT) as r:
        return json.load(r)


class Registry:
    def __init__(self, cache: Path = CACHE, call: Callable[[str], dict] = _call, clock=time.time):
        self.path, self.call, self.clock = cache, call, clock
        self.saved = json.loads(cache.read_text()) if cache.exists() else {}

    def check(self, npi: str | None) -> dict:
        if not npi:
            return {"npi": None, "status": "missing", "why": "no NPI on the referral"}
        if not luhn_ok(npi):
            return {"npi": npi, "status": "invalid", "why": "the check digit does not fit: a digit is wrong"}
        old = self.saved.get(npi)
        if old and self.clock() - old["at"] < KEEP[old["status"]]:
            return {k: v for k, v in old.items() if k != "at"} | {"cached": True}
        try:
            got = self._read(npi, self.call(npi))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, TypeError) as e:
            return {"npi": npi, "status": "could_not_check", "why": f"the registry did not answer ({type(e).__name__})"}
        self.saved[npi] = got | {"at": self.clock()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.saved, indent=1, sort_keys=True))
        tmp.replace(self.path)
        return got | {"cached": False}

    @staticmethod
    def _read(npi: str, reply: dict) -> dict:
        if "results" not in reply:                      # the API reports its own errors with status 200
            raise ValueError("unexpected reply")
        row = next((r for r in reply["results"] if str(r["number"]) == npi), None)
        if row is None or row["basic"].get("status") != "A":
            return {"npi": npi, "status": "not_found", "why": "no active record in the registry"}
        b = row["basic"]
        person = row["enumeration_type"] == "NPI-1"
        place = next((a for a in row["addresses"] if a["address_purpose"] == "LOCATION"), {})
        return {"npi": npi, "status": "registered", "why": "", "kind": "person" if person else "organization",
                "name": f"{b.get('first_name', '')} {b.get('last_name', '')}".strip() if person
                        else b.get("organization_name", ""),
                "city": place.get("city", ""), "state": place.get("state", ""),
                "specialty": next((t["desc"] for t in row.get("taxonomies", []) if t.get("primary")), "")}
