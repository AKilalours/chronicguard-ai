"""The FHIR client against a local fake server with one planted fault at a time. No internet. docs/decisions.md, entry 14."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from src.warehouse import fhir_api
from src.warehouse.fhir_api import Client, pull

N = 120                                                     # patients on the fake server, two visits each
PATIENTS = [{"resourceType": "Patient", "id": f"p{i:03d}", "gender": "female", "birthDate": "1961-04-23",
             "name": [{"family": "Realname"}], "address": [{"line": ["1 Real Street"]}]} for i in range(N)]
VISITS = [{"resourceType": "Encounter", "id": f"v{i:03d}{k}", "status": "finished", "class": {"code": "AMB"},
           "subject": {"reference": f"Patient/p{i:03d}", "display": "Realname"}, "period": {"start": "2026-01-02T10:00:00Z"}}
          for i in range(N) for k in "ab"]


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body=b"", headers=()):
        self.send_response(code)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        s = self.server
        s.asked += 1
        u = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        kind, start, count = u.path.strip("/"), int(q.get("start", 0)), int(q["_count"])
        rows = PATIENTS if kind == "Patient" else [v for v in VISITS if v["subject"]["reference"][8:] in q["patient"].split(",")]
        base = f"http://127.0.0.1:{s.server_port}"
        page = rows[start:start + count]
        b = {"resourceType": "Bundle", "total": len(rows), "entry": [{"resource": r} for r in page], "link": []}
        if start + count < len(rows):
            b["link"] = [{"relation": "next", "url": f"{base}{u.path}?{u.query.split('&start=')[0]}&start={start + count}"}]
        target = kind == s.where[0] and start == s.where[1]
        s.hits += target
        if target and s.hits <= s.times:
            answer = s.fault(self, b, base)
            if answer is None:
                return
            b = answer
        self.send(200, json.dumps(b).encode())


def status(code, *headers):
    return lambda h, b, base: h.send(code, b"", headers)


def slow(h, b, base):
    time.sleep(0.6)


def cut_off(h, b, base):
    h.send_response(200)
    h.send_header("Content-Length", "5000")
    h.end_headers()
    h.wfile.write(b'{"resourceType"')


def change(**new):
    return lambda h, b, base: {k: v for k, v in (b | new).items() if v is not None}


def other_server(h, b, base):
    return b | {"link": [{"relation": "next", "url": "http://localhost:9/Patient?_count=50"}]}


def loop(h, b, base):
    return b | {"link": [{"relation": "next", "url": base + h.path}]}


def drop_one(h, b, base):
    return b | {"entry": b["entry"][1:]}


def double(h, b, base):
    return b | {"entry": b["entry"] + b["entry"][:5]}


def wrong_patient(h, b, base):
    return b | {"entry": [{"resource": e["resource"] | {"subject": {"reference": "Patient/someone"}}} for e in b["entry"]]}


@pytest.fixture
def serve():
    running = []

    def start(fault=None, times=0, where=("Patient", 50)):
        s = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        s.fault, s.times, s.where, s.hits, s.asked = fault, times, where, 0, 0
        threading.Thread(target=s.serve_forever, args=(0.01,), daemon=True).start()
        running.append(s)
        return s
    yield start
    for s in running:
        s.shutdown()
        s.server_close()


def client(s, waits=None):
    return Client(f"http://127.0.0.1:{s.server_port}", pause=0, timeout=0.3, sleep=(waits if waits is not None else []).append)


def saved(folder):
    d = json.loads((folder / "progress.json").read_text())
    return sorted(d["patients"]["rows"]), sorted(k for v in d["visits"].values() for k in v.get("rows", {}))


ALL = ([p["id"] for p in PATIENTS], sorted(v["id"] for v in VISITS))
V = ("Encounter", 0)
ONCE = {"429 then fine": status(429, ("Retry-After", "7")), "503 then fine": status(503), "timeout then fine": slow,
        "cut off then fine": cut_off, "records sent twice": double}
FOREVER = {"429 always": status(429), "asks to wait an hour": status(429, ("Retry-After", "3600")), "500 always": status(500),
           "404": status(404), "timeout always": slow, "cut off always": cut_off, "page repeats": loop, "next on another server": other_server,
           "redirect elsewhere": status(302, ("Location", "http://localhost:9/")), "one record missing": drop_one,
           "pages stop early": change(link=[]), "total too high": change(total=999), "total too low": change(total=100, link=[]),
           "empty page": change(entry=[]), "error page as JSON": change(resourceType="OperationOutcome"),
           "entry without ID": change(entry=[{"resource": {"resourceType": "Patient"}}])}


def test_healthy(serve, tmp_path):
    r = pull(client(serve()), tmp_path)
    assert (r["status"], r["patients"], r["visits"]) == ("complete", N, 2 * N) and saved(tmp_path) == ALL


@pytest.mark.parametrize("where", [("Patient", 0), ("Patient", 50), V], ids=lambda w: f"{w[0]}{w[1]}")
@pytest.mark.parametrize("name", ONCE)
def test_passing_trouble_ends_complete(serve, tmp_path, name, where):
    r = pull(client(serve(ONCE[name], 1, where)), tmp_path)
    assert r["status"] == "complete" and saved(tmp_path) == ALL


@pytest.mark.parametrize("where", [("Patient", 50), V], ids=lambda w: f"{w[0]}{w[1]}")
@pytest.mark.parametrize("name", FOREVER)
def test_lasting_trouble_is_never_complete(serve, tmp_path, name, where):
    r = pull(client(serve(FOREVER[name], 10 ** 6, where)), tmp_path)
    assert r["status"] == "complete" and saved(tmp_path) == ALL or r["status"] == "could not fetch" and r["missing"]
    if where[0] == "Patient" or name not in ("page repeats", "next on another server", "pages stop early"):
        assert r["status"] == "could not fetch"


def test_no_total_is_not_complete(serve, tmp_path):
    s = serve(change(total=None), 10 ** 6, V)
    assert "did not state a total" in pull(client(s), tmp_path)["missing"][0]


def test_visit_of_another_patient(serve, tmp_path):
    r = pull(client(serve(wrong_patient, 1, V)), tmp_path)
    assert r["status"] == "could not fetch" and "did not ask for" in r["missing"][0]


def test_a_later_run_continues(serve, tmp_path):
    s = serve(status(500), 4)
    first = pull(client(s), tmp_path)
    assert first["status"] == "could not fetch" and "70 missing" in first["missing"][0]
    before = s.asked
    assert pull(client(s), tmp_path)["status"] == "complete" and saved(tmp_path) == ALL
    assert s.asked - before == 2 + 6                        # the two pages left and the visits, not page one again


def test_an_expired_page_link_starts_again_without_doubles(serve, tmp_path):
    s = serve(status(410), 2)
    assert pull(client(s), tmp_path)["status"] == "could not fetch"
    assert pull(client(s), tmp_path)["status"] == "complete" and saved(tmp_path) == ALL


def test_waits_as_long_as_the_server_asks(serve, tmp_path):
    waits = []
    pull(client(serve(status(429, ("Retry-After", "7")), 1), waits), tmp_path)
    assert 7 in waits


def test_never_more_than_asked(serve, tmp_path):
    r = pull(client(serve()), tmp_path, most=70)
    assert (r["status"], r["patients"], r["visits"]) == ("complete", 70, 140)


def test_names_addresses_and_full_birth_dates_are_not_saved(serve, tmp_path):
    pull(client(serve()), tmp_path)
    text = (tmp_path / "progress.json").read_text()
    assert not any(x in text for x in ("Realname", "Real Street", "1961-04-23")) and '"1961"' in text


def test_limits():
    assert (fhir_api.PATIENTS, fhir_api.PAUSE, fhir_api.TRIES, fhir_api.LONGEST_WAIT) == (200, 1.0, 4, 60)


def test_the_documents_show_the_live_report():
    root = Path(__file__).resolve().parents[2]
    r = json.loads((root / "results" / "fhir_live_pull.json").read_text())
    text = (root / "docs" / "ehr_integration_options.md").read_text()
    s, h = r["smart"], r["hapi"]
    for line in (f"| Ended as | {s['status']} | {h['status']} |",
                 f"| {s['patients']} of {s['patients_on_server']:,} | {h['patients']} of {h['patients_on_server']:,} |",
                 f"| {s['visits']:,} | {h['visits']:,} |", f"| {s['patients_without_birth_year']} | {h['patients_without_birth_year']} |",
                 f"| {s['requests']}, {s['retries']} | {h['requests']}, {h['retries']} |", f"| {s['seconds']} seconds | {h['seconds']} seconds |"):
        assert line in text, line
    assert f"{s['visits']:,} visits from SMART" in (root / "README.md").read_text() and "\u2014" not in text
