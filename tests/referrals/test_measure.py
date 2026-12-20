"""The measurement script, rehearsed on development packets: the held-out run happens once and must not fail midway."""

import json

import pytest

from src.referrals import measure, score, vision_reader
from src.referrals.invent import FIELDS


def test_rehearsal_on_development_packets(monkeypatch):
    monkeypatch.setattr(vision_reader, "ask", lambda img, fields: {f: None for f in fields})
    report = json.loads(json.dumps(measure.run("dev", first=6)))
    assert report["packets"] == 6 and len(report["readings"]) == 6
    for k in ("rules", "full"):
        assert report["totals"][k]["fields"] == 48
        lo, hi = report["intervals_95"][k]["field_accuracy"]
        assert lo <= report["totals"][k]["field_accuracy"] <= hi
    assert report["unseen_layouts"]["rules"]["packets"] == 0
    assert report["ship_rule"]["full_system_ships"] in (True, False)


def test_heldout_is_scored_once(tmp_path, monkeypatch):
    monkeypatch.setattr(measure, "RESULTS", tmp_path)
    monkeypatch.setattr(measure, "run", lambda split: pytest.fail("it ran again"))
    (tmp_path / "referrals_heldout.json").write_text("{}")
    with pytest.raises(SystemExit, match="scored once"):
        measure.main(["heldout"])


def row(missing=()):
    values = {"patient_name": "Yara Foxgloveson", "patient_dob": "1942-11-27", "referring_npi": "1356609812",
              "diagnosis_codes": ["M54.50", "I10"], "requested_service": "Screening colonoscopy",
              "insurance_id": "PC-6727-3755", "payer": "Tidewell Care", "signature_present": True}
    for f in missing:
        values[f] = False if f == "signature_present" else None
    return {"packet_id": "x", "layout": "A", "values": values, "missing": sorted(missing)}


def test_scoring_counts_by_hand():
    """3 missing items, 2 of them reported, 1 item wrongly reported missing, 1 made-up value."""
    r = row(["payer", "insurance_id", "signature_present"])
    got = r["values"] | {"payer": "Tidewell Care", "patient_name": None}
    t = score.totals([score.packet_score(got, r)])
    assert t["field_accuracy"] == 6 / 8
    assert (t["missing_precision"], t["missing_recall"]) == (2 / 3, 2 / 3)


def test_format_does_not_matter_but_characters_do():
    r = row()
    same = r["values"] | {"diagnosis_codes": ["I10", "M5450"], "insurance_id": "pc67273755", "patient_name": "YARA FOXGLOVESON"}
    assert all(score.packet_score(same, r)["right"].values())
    assert not score.packet_score(r["values"] | {"insurance_id": "PC-6727-3756"}, r)["right"]["insurance_id"]
    assert set(score.packet_score(same, r)["right"]) == set(FIELDS)
