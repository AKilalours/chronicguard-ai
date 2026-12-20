"""The dbt models and their tests, on the 25 committed patients."""

import duckdb
import pytest

from src.warehouse import check_dbt
from src.warehouse.load import DuckWarehouse, load


@pytest.fixture(scope="module")
def warehouse(landed, tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "warehouse.duckdb"
    wh = DuckWarehouse(path)
    load(wh, landed)
    wh.close()
    return path


def test_every_dbt_test_passes_on_clean_data_and_fails_on_its_planted_row(warehouse):
    r = check_dbt.check(warehouse)
    silent = [t["test"] for t in r["detail"] if not t["failing_rows_clean"] == 0 < t["failing_rows_planted"]]
    assert not silent and r["pass_on_clean_data"] == r["fail_on_planted_row"] == r["tests"] >= 70


def test_no_referral_has_waited_a_negative_number_of_days(warehouse, tmp_path):
    db = tmp_path / "warehouse.duckdb"
    db.write_bytes(warehouse.read_bytes())
    assert check_dbt.dbt("run", db, tmp_path / "t").returncode == 0
    con = duckdb.connect(str(db))
    assert con.execute("SELECT count(*), min(days_since_received) >= 0 FROM marts.referral WHERE days_since_received IS NOT NULL"
                       ).fetchone() == (839, True)
    con.close()


# bad rows as they would arrive, and the dbt test that must stop each
ARRIVING = {
    "UPDATE raw.fhir_claim SET patient_id = 'ghost' WHERE claim_id = (SELECT min(claim_id) FROM raw.fhir_claim)":
        "relationships_claim_patient_id__patient_id__ref_patient_",
    "INSERT INTO raw.fhir_patient SELECT * FROM raw.fhir_patient LIMIT 1": "unique_patient_patient_id",
    "UPDATE raw.fhir_encounter SET class_code = 'ZZ' WHERE encounter_id = (SELECT max(encounter_id) FROM raw.fhir_encounter)":
        "accepted_values_encounter_encounter_class__ambulatory__emergency__inpatient__virtual__home",
    "DELETE FROM raw.csv_claim WHERE claim_id = (SELECT max(claim_id) FROM raw.csv_claim)": "accepted_values_claim_found_in__both",
    "UPDATE raw.csv_claim_line SET payment = '999999' WHERE line_id = (SELECT min(line_id) FROM raw.csv_claim_line "
    "WHERE line_type = 'PAYMENT')": "claim_money_adds_up",
    "UPDATE raw.referral SET received_on = NULL WHERE referral_id = 'sim-0001'": "not_null_referral_received_on",
}


def test_bad_rows_in_the_feed_stop_a_real_build(warehouse, tmp_path):
    db = tmp_path / "warehouse.duckdb"
    db.write_bytes(warehouse.read_bytes())
    con = duckdb.connect(str(db))
    for sql in ARRIVING:
        con.execute(sql)
    con.close()
    assert check_dbt.dbt("run", db, tmp_path / "t").returncode == 0
    assert check_dbt.dbt("test", db, tmp_path / "t").returncode == 1
    got = check_dbt.outcomes(tmp_path / "t")
    assert {t: got.get(t) for t in ARRIVING.values()} == dict.fromkeys(ARRIVING.values(), "fail")


def test_an_unreadable_date_stops_the_build(warehouse, tmp_path):
    db = tmp_path / "warehouse.duckdb"
    db.write_bytes(warehouse.read_bytes())
    con = duckdb.connect(str(db))
    con.execute("UPDATE raw.referral SET received_on = '31/12/2026' WHERE referral_id = 'sim-0001'")
    con.close()
    done = check_dbt.dbt("build", db, tmp_path / "t")
    assert done.returncode == 1 and "31/12/2026" in done.stdout
