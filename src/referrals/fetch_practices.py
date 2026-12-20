"""Collect organization NPIs from the public registry, for the invented referrals to name as referring practice.

Only organizations (NPI-2) whose names look like institutions: names that carry a person's name are skipped.
Only the NPI, name, city, state and specialty are kept. The registry also lists each organization's authorized
official, a real person, and that is never stored.

    python -m src.referrals.fetch_practices
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

URL = "https://npiregistry.cms.hhs.gov/api/"
OUT = Path(__file__).resolve().parents[2] / "data" / "referrals" / "practices.json"
STATES = "NY NJ PA OH IL MI MN WI IA MO KS TX AZ CO WA OR CA NC GA FL".split()
WANTED = re.compile(r"\b(COMMUNITY HEALTH|HEALTH CENTER|MEDICAL CENTER|HOSPITAL|FAMILY HEALTH|REGIONAL|COUNTY)\b")
PERSONAL = re.compile(r"\b(MD|M D|DO|DR|PC|PA|PLLC|LLC|INC|DDS|ESTATE|APRN|NP|JR|SR)\b|[^A-Z .&'-]")


def ask(state: str, name: str) -> list[dict]:
    q = urllib.parse.urlencode({"version": "2.1", "enumeration_type": "NPI-2", "state": state,
                                "organization_name": name, "limit": 50})
    with urllib.request.urlopen(f"{URL}?{q}", timeout=30) as r:
        return json.load(r).get("results", [])


def keep(row: dict) -> dict | None:
    name = row["basic"].get("organization_name", "").strip()
    if row["basic"].get("status") != "A" or not WANTED.search(name) or PERSONAL.search(name) or len(name) > 36:
        return None
    place = next((a for a in row["addresses"] if a["address_purpose"] == "LOCATION"), row["addresses"][0])
    tax = next((t for t in row["taxonomies"] if t.get("primary")), {})
    return {"npi": row["number"], "name": name, "city": place["city"], "state": place["state"],
            "specialty": tax.get("desc", "")}


def main() -> None:
    jobs = [(s, n) for s in STATES for n in ("COMMUNITY HEALTH*", "FAMILY HEALTH*", "REGIONAL MEDICAL*")]
    with ThreadPoolExecutor(4) as pool:
        rows = [r for batch in pool.map(lambda j: ask(*j), jobs) for r in batch]
    by_name: dict[str, dict] = {}
    for p in filter(None, map(keep, rows)):
        by_name.setdefault(p["name"], p)
    chosen = sorted(by_name.values(), key=lambda p: p["npi"])[:120]
    OUT.write_text(json.dumps(chosen, indent=1) + "\n")
    print(f"{len(chosen)} practices")


if __name__ == "__main__":
    main()
