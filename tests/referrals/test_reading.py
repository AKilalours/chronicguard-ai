"""Both readers, on development packets and on pages drawn here. Held-out packets are never opened by these tests."""

import json
import random
import re

import pytest

from src.referrals import generate, normalize, rules_reader, score, vision_reader
from src.referrals.invent import FIELDS, make, practices
from src.referrals.layouts import CLINIC, CLINIC_NPI, SEEN
from src.referrals.ocr import Word, prepare, read
from src.referrals.reader import read_packet
from src.referrals.rules_reader import Found

DEV = json.loads((generate.PACKETS / "dev.answers.json").read_text())


def words(text):
    return [Word(t, 95, 100 + 90 * i, 100, 80, 30, "1") for i, t in enumerate(text.split())]


@pytest.mark.parametrize("layout", list(SEEN))
def test_clean_page_is_read(layout):
    """A clean page of every development layout, with rules alone: 7 of 8 fields right, 5 on the handwritten one."""
    p = make("t", layout, practices("dev"), random.Random(3))
    img = SEEN[layout](p, random.Random(3)).img
    got = rules_reader.read_rules(img, read(img))
    s = score.packet_score({f: x.value for f, x in got.items()}, {"packet_id": "t", "layout": layout, "values": p.values,
                                                                           "missing": sorted(p.missing_how)})
    assert sum(s["right"].values()) >= (5 if layout == "F" else 7), s["right"]


@pytest.mark.parametrize("turn", [90, 180, 270])
def test_turned_pages_come_upright(turn):
    row = next(r for r in DEV if r["look"]["turn"] == turn and r["look"]["quality"] != "bad"
               and r["layout"] != "F")                      # F is handwritten, which the rules read poorly either way
    got = read_packet((generate.PACKETS / "dev" / row["file"]).read_bytes()).values
    assert sum(score.right(f, got[f], row["values"][f]) for f in FIELDS) >= 5


def test_cover_sheet_is_skipped():
    row = next(r for r in DEV if r["look"]["cover"] and r["look"]["quality"] == "clean")
    assert read_packet((generate.PACKETS / "dev" / row["file"]).read_bytes()).page == 2


def test_label_words_inside_a_value_are_not_labels():
    """Harborline Health Plan was once cut to Harborline, because "Health Plan" is also a label."""
    row = [Word("Plan:", 95, 100, 100, 80, 30, "1"), Word("Harborline", 95, 200, 100, 170, 30, "1"),
           Word("Health", 95, 380, 100, 100, 30, "1"), Word("Plan", 95, 490, 100, 70, 30, "1")]
    assert [h[0] for h in rules_reader._find_labels(row)] == ["payer"]


def test_rules_do_not_know_the_heldout_wording():
    """docs/decisions.md, 1: labels seen only in layouts I to L are not added to the rules."""
    for label in ["client", "birthdate", "coverage with", "card number", "problem codes", "nat'l provider id",
                  "carrier", "beneficiary number", "condition codes", "what is needed", "born on", "indication",
                  "kindly arrange", "coded as"]:
        for pattern in rules_reader.LABELS.values():
            assert not re.search(rf"(?<![a-z])(?:{pattern})(?![a-z])", label), label


@pytest.mark.parametrize("printed,want", [("03/04/1961", "1961-03-04"), ("1961-03-04", "1961-03-04"),
                                          ("March 4, 1961", "1961-03-04"), ("4 Mar 1961", "1961-03-04"),
                                          ("13/40/1961", None), ("pending", None)])
def test_dates(printed, want):
    assert normalize.a_date(printed) == want


def test_a_wrong_code_is_not_repaired():
    assert normalize.diagnosis("M54.5") == ["M54.5"]        # retired; the reader reports it, the check rejects it


def test_fillers_are_blank():
    assert all(normalize.is_blank(s) for s in ["pending", "N/A", "will send", "unknown", "null", "", None, "__"])


def fake_model(monkeypatch, answer):
    monkeypatch.setattr(vision_reader, "ask", lambda img, fields: {f: answer.get(f) for f in fields})


def test_model_is_not_asked_about_settled_fields(monkeypatch):
    def never(img, fields):
        raise AssertionError("asked")
    monkeypatch.setattr(vision_reader, "ask", never)
    found = {f: Found("x", True) for f in FIELDS}
    assert vision_reader.finish(None, [], found) == found


@pytest.mark.parametrize("field,made_up", [
    ("patient_name", "John Smith"),                 # nothing like it on the page
    ("requested_service", CLINIC),                  # the clinic's name, as seen on dev-002
    ("insurance_id", CLINIC_NPI),                   # the clinic's NPI, as seen on dev-005
    ("referring_npi", CLINIC_NPI),
    ("payer", "NFT0644410")])                       # the member number, as seen on dev-030
def test_made_up_answers_are_refused(monkeypatch, field, made_up):
    fake_model(monkeypatch, {field: made_up})
    page = words(f"{CLINIC} {CLINIC_NPI} NFT0644410 Yara Foxgloveson")
    found = {f: Found("x", True) for f in FIELDS} | {field: Found(None, False)}
    assert vision_reader.finish(None, page, found)[field].value is None


def test_a_supported_answer_is_used(monkeypatch):
    fake_model(monkeypatch, {"patient_name": "Yara Foxgloveson"})
    found = {f: Found("x", True) for f in FIELDS} | {"patient_name": Found(None, False)}
    got = vision_reader.finish(None, words("Client Yara Foxg1oveson"), found)["patient_name"]
    assert (got.value, got.source) == ("Yara Foxgloveson", "vision")


def test_without_the_model_the_rules_answer_stands(monkeypatch):
    def down(img, fields):
        raise vision_reader.ModelDown("no answer")
    monkeypatch.setattr(vision_reader, "ask", down)
    row = next(r for r in DEV if r["look"]["quality"] == "clean" and r["missing"])
    got = read_packet((generate.PACKETS / "dev" / row["file"]).read_bytes(), vision=True)
    assert got.page >= 1 and ("rules only" in got.note or all(f.settled for f in got.fields.values()))
