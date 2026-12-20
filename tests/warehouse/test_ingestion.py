"""FHIR, claims CSV and ADT loading, on the 25 committed Synthea patients and the public ADT samples."""

import csv
import json
import shutil

import pytest
import sqlglot

from src.warehouse import check_ingestion, fhir, hl7v2, landing
from src.warehouse import load as loader
from src.warehouse.synthea import EHR, SAMPLE


def test_the_pass_rule_holds_on_the_sample(tmp_path):
    report = check_ingestion.check(SAMPLE, tmp_path / "landing", tmp_path / "c.duckdb")
    assert all(report["passed"].values()), report


def test_the_check_notices_a_lost_and_a_changed_record(loaded):
    loaded.run("DELETE FROM raw.fhir_encounter WHERE encounter_id = (SELECT min(encounter_id) FROM raw.fhir_encounter)")
    loaded.run("UPDATE raw.fhir_patient SET birth_date = '1900-01-01' WHERE patient_id = "
               "(SELECT min(patient_id) FROM raw.fhir_patient)")
    got = check_ingestion.compare(loaded, SAMPLE)
    assert got["encounters"]["only_in_csv"] == 1 and got["patients"]["differences"]["birth_date"] == 1


def test_the_check_notices_a_leaked_ssn(loaded):
    ssn = check_ingestion.table(SAMPLE, "patients")[0]["SSN"]
    loaded.run("UPDATE raw.fhir_patient SET address = ? || ' Main St' WHERE patient_id = "
               "(SELECT min(patient_id) FROM raw.fhir_patient)", [ssn])
    assert check_ingestion.hidden_found(loaded, SAMPLE)["ssn"]["in_warehouse"] == 1


def copy_of(landed, tmp_path):
    return shutil.copytree(landed, tmp_path / "again")


def test_a_changed_record_replaces_the_old_one(loaded, landed, tmp_path):
    folder = copy_of(landed, tmp_path)
    with open(folder / "fhir_patient.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    rows[0]["city"] = "New City"
    with open(folder / "fhir_patient.csv", "w", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    assert loader.load(loaded, folder)["fhir_patient"]["new"] == 0
    assert loaded.run("SELECT city FROM raw.fhir_patient WHERE patient_id = ?", [rows[0]["patient_id"]]) == [("New City",)]


def deliver(wh, folder, day, city):
    with open(folder / "fhir_patient.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    rows[0]["city"] = city
    with open(folder / "fhir_patient.csv", "w", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    (folder / "MANIFEST.json").write_text(json.dumps({"day": day}))
    r = loader.load(wh, folder)["fhir_patient"]
    return r["new"], r["changed"], wh.run("SELECT city FROM raw.fhir_patient WHERE patient_id = ?", [rows[0]["patient_id"]])[0][0]


def test_an_older_file_never_overwrites_a_newer_row(loaded, landed, tmp_path):
    folder = copy_of(landed, tmp_path)
    assert deliver(loaded, folder, "2026-09-02", "A") == (0, 1, "A")
    assert deliver(loaded, folder, "2026-09-05", "A") == (0, 0, "A")        # confirmed, nothing written
    assert deliver(loaded, folder, "2026-09-03", "B") == (0, 0, "A")        # from in between: left out
    assert deliver(loaded, folder, "2026-09-06", "B") == (0, 1, "B")


def test_the_change_log_has_both_versions_and_no_names(loaded, landed, tmp_path):
    last = loaded.run("SELECT max(change_no) FROM raw.change_log")[0][0]
    deliver(loaded, copy_of(landed, tmp_path), "2026-09-02", "A")
    assert loaded.run("SELECT table_name, version FROM raw.change_log WHERE change_no > ? ORDER BY change_no", [last]) == \
        [("fhir_patient", "old"), ("fhir_patient", "new")]
    assert {r[0] for r in loaded.run("SELECT column_name FROM duckdb_columns() WHERE table_name = 'change_log'")} == \
        {"change_no", "batch_id", "table_name", "version", *loader.CHANGE_IDS}


def test_a_broken_batch_leaves_everything_as_it_was(loaded, landed, tmp_path, monkeypatch):
    before = check_ingestion.content_hash(loaded)
    folder = copy_of(landed, tmp_path)
    with open(folder / "referral.csv", "a", newline="") as f:
        csv.writer(f).writerow(["new-one"] + [""] * (len(landing.TABLES["referral"][0]) - 1))
    real = loader.write
    monkeypatch.setattr(loader, "write", lambda t: real(t)[:3] + ["SELECT nope"])
    with pytest.raises(Exception, match="nope"):
        loader.load(loaded, folder)
    assert check_ingestion.content_hash(loaded) == before


def test_bad_batches_are_refused(loaded, landed, tmp_path):
    folder = copy_of(landed, tmp_path)
    path = folder / "csv_payer.csv"
    good = path.read_text()
    path.write_text(good + good.splitlines()[1] + "\n")
    with pytest.raises(ValueError, match="repeated"):
        loader.load(loaded, folder)
    path.write_text(good.replace("payer_name", "name", 1))
    with pytest.raises(ValueError, match="columns changed"):
        loader.load(loaded, folder)
    path.write_text(good)
    (folder / "READY").unlink()
    with pytest.raises(FileNotFoundError):
        loader.load(loaded, folder)


def test_the_shared_sql_is_also_snowflake_sql():
    """Parsed with Snowflake's grammar. Real proof needs Snowflake itself; that is the trial run of PR C."""
    for sql in loader.ddl() + [q for t in landing.TABLES for q in [loader.changes(t), loader.confirm(t), *loader.write(t)]]:
        assert sqlglot.parse_one(sql, read="snowflake")


# ---- FHIR
@pytest.mark.parametrize("given,want", [("2024-07-01T09:00:00-04:00", "2024-07-01 13:00:00"),
                                        ("2024-12-31T22:00:00-05:00", "2025-01-01 03:00:00"),
                                        ("2024-07-01T09:00:00Z", "2024-07-01 09:00:00"), (None, None)])
def test_times_become_utc(given, want):
    assert fhir.utc(given) == want


def test_a_time_without_a_zone_is_refused():
    with pytest.raises(ValueError, match="without a zone"):
        fhir.utc("2024-07-01T09:00:00")


def test_references():
    assert fhir.ref({"reference": "urn:uuid:abc"}) == fhir.ref({"reference": "Patient/abc"}) == \
        fhir.ref({"reference": "Organization?identifier=https://x.org/y|abc"}) == "abc"


def test_not_a_bundle(tmp_path):
    (tmp_path / "x.json").write_text(json.dumps({"resourceType": "Patient"}))
    with pytest.raises(ValueError, match="not a FHIR bundle"):
        list(fhir.rows(tmp_path / "x.json"))


# ---- HL7 v2
def adt(name):
    return hl7v2.row((EHR / "adt" / f"{name}.hl7").read_text())


def test_public_adt_samples():
    duck = adt("ADT01-23")
    assert (duck["event_type"], duck["mrn"], duck["last_name"], duck["birth_date"], duck["admitted_at"]) == \
        ("A01", "10006579", "DUCK", "1924-10-10", "2005-01-10 04:55:02")
    merge = adt("ADT-A40-01")
    assert (merge["event_type"], merge["mrn"], merge["merged_from_mrn"]) == ("A40", "12345", "56789")


def test_ssn_among_the_patient_ids_is_left_out():
    text = (EHR / "adt" / "ADT-A01-01.hl7").read_text()
    assert "123456789" in text and "123456789" not in json.dumps(adt("ADT-A01-01"))
    swapped = "MSH|^~\\&|A|||||X|ADT^A01|1|P|2.5\rPID|1||999112222^^^SSA^SS~77^^^H^MR||DOE^JO"
    assert hl7v2.row(swapped)["mrn"] == "77"
    assert hl7v2.row(swapped.replace("~77^^^H^MR", ""))["mrn"] is None


def test_different_events_with_one_message_number_stay_apart():
    """Four of the public samples all carry the message number MSG00001."""
    rows = [adt(n) for n in ("ADT-A01-01", "ADT-A03-01", "ADT-A04-01", "ADT-A08-01")]
    assert len({r["control_id"] for r in rows}) == 1 and len({r["event_id"] for r in rows}) == 4


def test_other_separators_and_escapes():
    r = hl7v2.row("MSH#*~\\&#APP#####X#ADT*A04#9#P#2.5\rPID#1##5***H*MR##O\\S\\Neil \\T\\ Co*Al\r")
    assert (r["event_type"], r["mrn"], r["last_name"], r["first_name"]) == ("A04", "5", "O*Neil & Co", "Al")


@pytest.mark.parametrize("text", ["", "PID|1", "MSH|^~\\&|A|||||X|ORU^R01|1|P|2.5"])
def test_not_adt(text):
    with pytest.raises(hl7v2.NotAdt):
        hl7v2.row(text)


# ---- referrals
def test_referrals_say_where_they_come_from(loaded):
    assert loaded.run("SELECT source, count(*), count(ehr_patient_id) FROM raw.referral GROUP BY source ORDER BY source") \
        == [("fax_packet", 300, 0), ("simulated", 600, 600)]
    assert loaded.run("SELECT count(*) FROM raw.referral r LEFT JOIN raw.fhir_patient p ON p.patient_id = r.ehr_patient_id "
                      "WHERE r.source = 'simulated' AND p.patient_id IS NULL") == [(0,)]
    assert loaded.run("SELECT count(*) FROM raw.referral WHERE is_complete = 'true' AND "
                      "(missing_items IS NOT NULL OR wrong_codes IS NOT NULL OR npi_status <> 'registered')") == [(0,)]
