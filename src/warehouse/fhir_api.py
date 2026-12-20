"""Pull test patients and their visits from a public FHIR R4 server: docs/decisions.md, entry 14.

    python -m src.warehouse.fhir_api            # both servers, test data only, at most 200 patients each

Every pull ends as "complete" or "could not fetch" with what is missing. Run it again to continue.
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit

SERVERS = {"smart": "https://r4.smarthealthit.org", "hapi": "https://hapi.fhir.org/baseR4"}
OUT = Path("data/ehr/fhir_api")
PATIENTS, PAGE, GROUP = 200, 50, 20             # patients per server, records per page, patients per visit question
TRIES, LONGEST_WAIT, TIMEOUT, PAUSE = 4, 60, 60, 1.0
MOST_BYTES = 20_000_000


class CouldNotFetch(Exception):
    pass


def patient(r: dict) -> dict:
    """Only these fields are kept. The birth date is cut to the year."""
    return {"id": r["id"], "sex": r.get("gender"), "birth_year": str(r.get("birthDate") or "")[:4] or None}


def visit(r: dict) -> dict:
    period = r.get("period") or {}
    return {"id": r["id"], "patient_id": ((r.get("subject") or {}).get("reference") or "").split("/")[-1] or None,
            "status": r.get("status"), "class": (r.get("class") or {}).get("code"),
            "started_at": period.get("start"), "ended_at": period.get("end")}


class Client:
    def __init__(self, base: str, pause: float = PAUSE, timeout: float = TIMEOUT, sleep=time.sleep):
        self.base, self.pause, self.timeout, self.sleep = base.rstrip("/"), pause, timeout, sleep
        self.requests = self.retries = 0

    def same_server(self, url: str) -> bool:
        a, b = urlsplit(url), urlsplit(self.base)
        return (a.scheme, a.netloc) == (b.scheme, b.netloc)

    def get(self, url: str) -> dict:
        """One bundle, or CouldNotFetch. Waits and tries again only when that can help."""
        for attempt in range(TRIES):
            self.sleep(self.pause)
            self.requests += 1
            wait = 2 ** attempt
            try:
                ask = urllib.request.Request(url, headers={"Accept": "application/fhir+json", "User-Agent": "fhir-test-client/1.0"})
                with urllib.request.urlopen(ask, timeout=self.timeout) as r:
                    if not self.same_server(r.url):
                        raise CouldNotFetch("the server sent us to another address")
                    body = r.read(MOST_BYTES + 1)
                if len(body) > MOST_BYTES:
                    raise CouldNotFetch("the answer is too large")
                bundle = json.loads(body)
                if not isinstance(bundle, dict) or bundle.get("resourceType") != "Bundle":
                    raise CouldNotFetch("the answer is not a FHIR bundle")
                return bundle
            except urllib.error.HTTPError as e:
                problem = f"HTTP {e.code}"
                if e.code != 429 and e.code < 500:
                    raise CouldNotFetch(problem) from None
                stated = e.headers.get("Retry-After") or ""
                if stated.isdigit():
                    wait = int(stated)
                    if wait > LONGEST_WAIT:
                        raise CouldNotFetch(f"{problem}, the server asks to wait {wait} seconds") from None
            except (OSError, ValueError) as e:          # no connection, timeout, cut-off answer, not JSON
                problem = type(e).__name__
            except Exception as e:
                if isinstance(e, CouldNotFetch):
                    raise
                problem = type(e).__name__              # http.client errors, such as an answer that stops halfway
            if attempt < TRIES - 1:
                self.retries += 1
                self.sleep(wait)
        raise CouldNotFetch(f"{problem} after {TRIES} tries")

    def listing(self, kind: str, query: dict, keep, most: int | None, state: dict, save) -> dict:
        """Follow the pages of one question. state holds the progress and is saved after every page."""
        first = f"{self.base}/{kind}?" + urlencode(query | {"_count": PAGE, "_total": "accurate"})
        if state.get("status") == "complete":
            return state
        url, continued = state.get("next") or first, bool(state.get("next"))
        rows, seen, totals = state.setdefault("rows", {}), set(), set()
        state.setdefault("repeated", 0)
        try:
            while True:
                if url in seen:
                    raise CouldNotFetch("the server repeats a page")
                seen.add(url)
                try:
                    bundle = self.get(url)
                except CouldNotFetch:
                    if not continued:
                        raise
                    seen.clear()
                    url, continued = first, False       # a saved page link has expired: ask again from the start
                    continue
                continued = False
                if isinstance(bundle.get("total"), int):
                    state["total"] = bundle["total"]
                    totals.add(bundle["total"])
                for e in bundle.get("entry") or []:
                    r = e.get("resource") or {}
                    if r.get("resourceType") != kind or not r.get("id"):
                        if r.get("resourceType") == "OperationOutcome" or (e.get("search") or {}).get("mode") == "include":
                            continue
                        raise CouldNotFetch(f"a record is not a {kind} with an ID")
                    if r["id"] in rows:
                        state["repeated"] += 1
                    elif most is None or len(rows) < most:
                        rows[r["id"]] = keep(r)
                follow = next((x.get("url") for x in bundle.get("link") or [] if x.get("relation") == "next"), None)
                if follow:
                    follow = urljoin(url, follow)
                    if not self.same_server(follow):
                        raise CouldNotFetch("the next page is on another server")
                state["next"] = follow
                save()
                if not follow or most is not None and len(rows) >= most:
                    break
                url = follow
            total = state.get("total")
            if total is None:
                raise CouldNotFetch("the server did not state a total, so a missing record would not be noticed")
            wanted = total if most is None else min(most, total)
            if len({t if most is None else min(most, t) for t in totals}) > 1:
                state["next"] = None
                raise CouldNotFetch(f"the total changed during the pull, from {min(totals)} to {max(totals)}")
            if len(rows) != wanted:
                state["next"] = None                    # the pages are finished, so the next run starts again
                raise CouldNotFetch(f"{len(rows)} records arrived, {wanted} expected")
            state |= {"status": "complete", "why": None}
        except CouldNotFetch as e:
            state |= {"status": "could not fetch", "why": str(e)}
        save()
        return state


def pull(client: Client, folder: Path, most: int = PATIENTS) -> dict:
    """Patients first, then the visits of those patients, 20 patients at a time."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "progress.json"
    state = json.loads(path.read_text()) if path.exists() else {"patients": {}, "visits": {}}

    def save():
        new = path.with_suffix(".new")
        new.write_text(json.dumps(state))
        new.replace(path)

    p = client.listing("Patient", {"_elements": "id,gender,birthDate", "_sort": "_id"}, patient, most, state["patients"], save)
    ids, missing = list(p["rows"]), []
    if p["status"] != "complete":
        goal = "an unknown number of" if p.get("total") is None else min(most, p["total"]) - len(ids)
        missing.append(f"patients: {p['why']} ({goal} missing)")
    else:
        for i in range(0, len(ids), GROUP):
            group = ids[i:i + GROUP]
            v = client.listing("Encounter", {"patient": ",".join(group), "_elements": "id,status,class,subject,period", "_sort": "_id"},
                               visit, None, state["visits"].setdefault(str(i), {}), save)
            if v["status"] == "complete" and any(r["patient_id"] not in group for r in v["rows"].values()):
                v |= {"status": "could not fetch", "why": "a visit belongs to a patient we did not ask for", "rows": {}, "next": None}
                save()
            if v["status"] != "complete":
                missing.append(f"visits of patients {i + 1} to {i + len(group)}: {v['why']}")
    visits = [r for v in state["visits"].values() for r in v.get("rows", {}).values()]
    return {"status": "could not fetch" if missing else "complete", "missing": missing,
            "patients_on_server": p.get("total"), "patients": len(ids), "visits": len(visits),
            "visits_stated": sum(v.get("total") or 0 for v in state["visits"].values()) if not missing else None,
            "visits_without_start": sum(not r["started_at"] for r in visits),
            "patients_without_birth_year": sum(not r["birth_year"] for r in p["rows"].values()),
            "requests": client.requests, "retries": client.retries}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", type=Path)
    a = ap.parse_args()
    out = {"measured": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "note": "Public test servers. Counts only, no records."}
    for name, base in SERVERS.items():
        began = time.monotonic()
        out[name] = {"server": base} | pull(Client(base), OUT / name) | {"seconds": round(time.monotonic() - began)}
        print(json.dumps(out[name], indent=1), flush=True)
    if a.report:
        a.report.write_text(json.dumps(out, indent=1) + "\n")
    raise SystemExit(0 if all(out[n]["status"] == "complete" for n in SERVERS) else 1)
