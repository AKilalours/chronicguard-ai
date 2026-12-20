"""Approval, the audit log, encryption and retention. Readings are made up here, so no OCR runs."""

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from src.referrals import store as st
from src.referrals import workflow
from src.referrals.invent import FIELDS
from src.referrals.npi import Registry
from src.referrals.reader import Reading
from src.referrals.rules_reader import Found
from tests.referrals.test_checks import GOOD, REPLY, Fake

FULL = {"patient_name": "Yara Foxgloveson", "patient_dob": "1942-11-27", "referring_npi": GOOD,
        "diagnosis_codes": ["M54.50"], "requested_service": "Lumbar facet joint injection",
        "insurance_id": "PEU28965443", "payer": "Bluequarry Insurance", "signature_present": True}
SECRETS = [b"Foxgloveson", b"FOXGLOVESON", b"1942-11-27", b"19421127", b"PEU28965443", b"M54.50", b"facet joint inj",
           b"PACKET BYTES"]


@pytest.fixture
def clock():
    return [datetime(2026, 12, 19, 9, 0, tzinfo=timezone.utc)]


@pytest.fixture
def desk(tmp_path, monkeypatch, clock):
    monkeypatch.setenv("REFERRALS_KEY", st.new_key())
    return workflow.Desk(st.Store(tmp_path / "r.db", lambda: clock[0]), Registry(tmp_path / "npi.json", Fake(REPLY)))


def receive(desk, monkeypatch, rid="R1", unsure=(), **changes):
    values = FULL | changes
    reading = Reading({f: Found(values[f], f not in unsure) for f in FIELDS}, 1)
    monkeypatch.setattr(workflow, "read_packet", lambda data, vision=False: reading)
    desk.receive(rid, b"PACKET BYTES", False)


def step(desk, action, rid="R1"):
    return next(s["proposal_id"] for s in desk.view(rid, "Test Reviewer")["steps"]
                if s["action"] == action and s["state"] == "proposed")


def steps(desk, rid="R1"):
    return {s["action"] for s in desk.view(rid, "Test Reviewer")["steps"] if s["state"] == "proposed"}


def test_nothing_is_written_until_a_person_approves(desk, monkeypatch):
    receive(desk, monkeypatch)
    assert steps(desk) == {"confirm_prior_auth", "build_270"} and desk.outputs("R1") == []
    out = desk.decide(step(desk, "build_270"), "Test Reviewer", True)
    name, text = desk.output(out, "Test Reviewer")
    assert name == "R1-270-TEST.txt" and "*T*:~" in text and "FOXGLOVESON*YARA" in text


def test_rejecting_writes_nothing(desk, monkeypatch):
    receive(desk, monkeypatch)
    assert desk.decide(step(desk, "build_270"), "Test Reviewer", False) is None
    assert desk.outputs("R1") == []


@pytest.mark.parametrize("who", ["", " ", "system", "System", "x"])
def test_only_a_named_person_can_decide(desk, monkeypatch, who):
    receive(desk, monkeypatch)
    with pytest.raises(ValueError):
        desk.decide(step(desk, "build_270"), who, True)


def test_the_database_refuses_what_the_app_should_never_do(desk, monkeypatch):
    """Straight SQL, as a bug in the app might do it."""
    receive(desk, monkeypatch)
    p, db = step(desk, "build_270"), desk.s.db
    for sql in [f"INSERT INTO output_file (proposal_id, name, created_at) VALUES ({p}, 'x', 'now')",
                f"UPDATE proposal SET state = 'approved' WHERE proposal_id = {p}",
                f"INSERT INTO decision VALUES ({p}, 'approved', 'system', 'now')",
                "INSERT INTO proposal (referral_id, version, action, state, created_at) VALUES ('R1', 1, 'build_270', "
                "'approved', 'now')",
                "UPDATE audit SET actor = 'someone else'", "DELETE FROM audit"]:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)
    desk.decide(p, "Test Reviewer", False)
    for sql in [f"UPDATE proposal SET state = 'approved' WHERE proposal_id = {p}", "DELETE FROM decision",
                "UPDATE decision SET verdict = 'approved'"]:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)


def test_a_step_is_decided_once(desk, monkeypatch):
    receive(desk, monkeypatch)
    p = step(desk, "build_270")
    desk.decide(p, "Test Reviewer", True)
    with pytest.raises(sqlite3.IntegrityError):
        desk.decide(p, "Second Reviewer", False)


def test_unsure_fields_come_first(desk, monkeypatch):
    receive(desk, monkeypatch, unsure=["insurance_id"], insurance_id="PEU2896544B")
    assert steps(desk) == {"check_reading"}
    desk.correct("R1", "Test Reviewer", {"insurance_id": "PEU28965443"})
    assert steps(desk) == {"confirm_prior_auth", "build_270"}


def test_what_the_model_read_is_always_compared_by_a_person(desk, monkeypatch):
    fields = {f: Found(FULL[f], True) for f in FIELDS} | {"insurance_id": Found("PEU28965443", True, "vision")}
    monkeypatch.setattr(workflow, "read_packet", lambda data, vision=False: Reading(fields, 1))
    desk.receive("R1", b"PACKET BYTES", True)
    assert steps(desk) == {"check_reading"}


def test_missing_signature_asks_the_practice_and_names_no_patient(desk, monkeypatch):
    receive(desk, monkeypatch, signature_present=False)
    assert steps(desk) == {"ask_practice", "confirm_prior_auth"}
    _, text = desk.output(desk.decide(step(desk, "ask_practice"), "Test Reviewer", True), "Test Reviewer")
    assert "- signature" in text and not any(s.decode() in text for s in SECRETS)


def test_registry_down_proposes_to_check_again_not_to_ask_the_practice(desk, monkeypatch):
    desk.registry.call = Fake(TimeoutError())
    receive(desk, monkeypatch)
    assert steps(desk) == {"check_npi_again", "confirm_prior_auth"}
    desk.registry.call = Fake(REPLY)
    desk.correct("R1", "Test Reviewer", {})
    assert "build_270" in steps(desk)


def test_a_correction_replaces_open_steps(desk, monkeypatch):
    receive(desk, monkeypatch)
    old = step(desk, "build_270")
    desk.correct("R1", "Test Reviewer", {"signature_present": False})
    assert "build_270" not in steps(desk)
    with pytest.raises(sqlite3.IntegrityError):
        desk.decide(old, "Test Reviewer", True)


def test_a_correction_that_makes_no_sense_changes_nothing(desk, monkeypatch):
    receive(desk, monkeypatch)
    with pytest.raises(ValueError):
        desk.correct("R1", "Test Reviewer", {"patient_dob": "someday"})
    assert desk.view("R1", "Test Reviewer")["values"] == FULL


def test_every_action_is_logged_and_the_chain_holds(desk, monkeypatch):
    receive(desk, monkeypatch, unsure=["payer"])
    desk.packet("R1", "Test Reviewer")
    desk.correct("R1", "Test Reviewer", {"payer": "Tidewell Care"})
    out = desk.decide(step(desk, "build_270"), "Test Reviewer", True)
    desk.output(out, "Test Reviewer")
    lines = desk.s.audit_lines("R1")
    assert [x["action"] for x in lines] == [
        "receive", "read", "check", "propose", "view_packet", "correct", "check", "propose", "propose", "view",
        "approved", "write_file", "open_file"]
    assert json.loads(lines[5]["detail"])["fields"] == ["payer"]
    assert desk.s.audit_intact()


def test_editing_the_log_behind_the_app_shows(desk, monkeypatch):
    receive(desk, monkeypatch)
    desk.s.db.execute("DROP TRIGGER audit_fixed")
    desk.s.db.execute("UPDATE audit SET actor = 'nobody' WHERE audit_id = 2")
    assert not desk.s.audit_intact()


def files_of(desk) -> bytes:
    path = desk.s.db.execute("PRAGMA database_list").fetchone()["file"]
    from pathlib import Path
    return b"".join(p.read_bytes() for p in Path(path).parent.iterdir())


def test_no_patient_text_on_disk_or_in_the_log(desk, monkeypatch):
    receive(desk, monkeypatch, unsure=["patient_name"])
    desk.correct("R1", "Test Reviewer", {"patient_name": "Yara Foxgloveson", "insurance_id": "PEU28965443"})
    for a in ("build_270", "confirm_prior_auth"):
        desk.output(desk.decide(step(desk, a), "Test Reviewer", True), "Test Reviewer")
    data = files_of(desk)
    assert not [s for s in SECRETS if s in data]


def test_the_app_path_keeps_no_readings(monkeypatch, tmp_path):
    """The reading cache is for measurement on invented packets. Without the switch nothing is written."""
    from src.referrals import generate, ocr
    from src.referrals.reader import read_packet
    monkeypatch.delenv("REFERRALS_CACHE")
    monkeypatch.setattr(ocr, "CACHE", tmp_path / "ocr")
    read_packet(next((generate.PACKETS / "dev").glob("*.png")).read_bytes())
    assert not (tmp_path / "ocr").exists()


def test_another_key_opens_nothing(desk, monkeypatch):
    receive(desk, monkeypatch)
    path = desk.s.db.execute("PRAGMA database_list").fetchone()["file"]
    monkeypatch.setenv("REFERRALS_KEY", st.new_key())
    from pathlib import Path
    with pytest.raises(ValueError, match="cannot decrypt"):
        workflow.Desk(st.Store(Path(path)), desk.registry).view("R1", "Test Reviewer")


def test_content_cannot_be_moved_to_another_referral(desk, monkeypatch):
    receive(desk, monkeypatch, "R1")
    receive(desk, monkeypatch, "R2")
    desk.s.db.execute("UPDATE referral SET content = (SELECT content FROM referral WHERE referral_id = 'R1') "
                      "WHERE referral_id = 'R2'")
    with pytest.raises(ValueError, match="cannot decrypt"):
        desk.view("R2", "Test Reviewer")


@pytest.mark.parametrize("key", ["", "short", "bm90IDMyIGJ5dGVz"])
def test_no_key_no_store(tmp_path, monkeypatch, key):
    monkeypatch.setenv("REFERRALS_KEY", key)
    with pytest.raises(st.KeyMissing):
        st.Store(tmp_path / "r.db")


def test_purge_after_30_days_only_when_everything_is_decided(desk, monkeypatch, clock):
    receive(desk, monkeypatch, "R1")
    receive(desk, monkeypatch, "R2")
    for a in ("build_270", "confirm_prior_auth"):
        desk.decide(step(desk, a, "R1"), "Test Reviewer", True)
    desk.decide(step(desk, "build_270", "R2"), "Test Reviewer", True)               # R2 keeps an open step
    clock[0] += timedelta(days=29)
    assert desk.s.purge(30) == []
    clock[0] += timedelta(days=2)
    assert desk.s.purge(30) == ["R1"]
    with pytest.raises(LookupError):
        desk.view("R1", "Test Reviewer")
    left = desk.s.db.execute("SELECT count(*) FROM output_file JOIN proposal USING (proposal_id) "
                             "WHERE referral_id = 'R1' AND (content IS NOT NULL OR detail IS NOT NULL)").fetchone()[0]
    assert left == 0 and desk.view("R2", "Test Reviewer")["values"] == FULL
    assert desk.s.audit_lines("R1")[-1]["action"] == "purge" and desk.s.audit_intact()


def test_report_row_points_to_nobody(desk, monkeypatch):
    receive(desk, monkeypatch)
    row = json.dumps(workflow.without_identity(desk.view("R1", "Test Reviewer"), "row 1")).encode()
    assert not [s for s in SECRETS + [GOOD.encode(), b"R1"] if s in row]
