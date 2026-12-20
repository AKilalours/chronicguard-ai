import csv

import pytest

from src.warehouse import landing
from src.warehouse.arrivals import DAYS, Arrivals
from src.warehouse.landing import TABLES
from src.warehouse.load import DuckWarehouse, load
from src.warehouse.synthea import SAMPLE


@pytest.fixture(scope="session")
def landed(tmp_path_factory):
    """The 25 committed patients, read once for all tests."""
    folder = tmp_path_factory.mktemp("landing")
    landing.write(SAMPLE, folder, workers=2)
    return folder


@pytest.fixture
def loaded(landed):
    wh = DuckWarehouse(":memory:")
    load(wh, landed)
    yield wh
    wh.close()


@pytest.fixture(scope="session")
def busy(landed, tmp_path_factory):
    """Ten visits a day with a claim and two lines each, for Sept and Oct 2026, copied from real sample rows."""
    out = tmp_path_factory.mktemp("busy")
    rows = {t: list(csv.DictReader(open(landed / f"{t}.csv", newline=""))) for t in TABLES}
    visits = {r["encounter_id"]: r for r in rows["fhir_encounter"]}
    claim = next(r for r in rows["fhir_claim"] if r["claim_type"] == "professional" and r["payer"] != "NO_INSURANCE")
    other = next(r for r in rows["csv_claim"] if r["claim_id"] == claim["claim_id"])
    lines = [r for r in rows["csv_claim_line"] if r["claim_id"] == claim["claim_id"]]
    assert any(r["method"] == "ECHECK" for r in lines)
    for d in DAYS[:60]:
        for i in range(10):
            at, new = f"{d} 15:{i:02d}:00", f"{d}-{i}"
            rows["fhir_encounter"].append(visits[claim["encounter_id"]] | {"encounter_id": f"e{new}", "started_at": at, "ended_at": at})
            rows["fhir_claim"].append(claim | {"claim_id": f"c{new}", "encounter_id": f"e{new}", "billed_from": at})
            rows["csv_claim"].append(other | {"claim_id": f"c{new}", "encounter_id": f"e{new}", "service_at": at})
            rows["csv_claim_line"] += [r | {"line_id": f"l{new}-{n}", "claim_id": f"c{new}", "line_at": at} for n, r in enumerate(lines)]
    for t, (columns, _) in TABLES.items():
        with open(out / f"{t}.csv", "w", newline="") as f:
            w = csv.DictWriter(f, columns)
            w.writeheader()
            w.writerows(rows[t])
    (out / "READY").write_text("complete\n")
    a = Arrivals(out)
    a.folder = out
    return a
