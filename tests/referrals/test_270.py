"""The 270 file and the prior authorization table."""

import json
import re
from datetime import datetime

import pytest

from src.referrals import generate, prior_auth, x12_270
from src.referrals.invent import DATA, SERVICES

NOW = datetime(2026, 12, 19, 9, 30)
GOOD = {"patient_name": "Yara Foxgloveson", "patient_dob": "1942-11-27", "referring_npi": "1356609812",
        "diagnosis_codes": ["M54.50"], "requested_service": "Lumbar facet joint injection",
        "insurance_id": "PEU28965443", "payer": "Bluequarry Insurance", "signature_present": True}
DONE = {"complete": True}


def test_whole_file():
    assert x12_270.build(GOOD, DONE, 7, NOW) == (
        "ISA*00*          *00*          *ZZ*EXAMPLECLINIC  *ZZ*ZZBLUEQU       *261219*0930*^*00501*000000007*0*T*:~\n"
        "GS*HS*EXAMPLECLINIC*ZZBLUEQU*20261219*0930*7*X*005010X279A1~\n"
        "ST*270*0001*005010X279A1~\n"
        "BHT*0022*13*REF000000007*20261219*0930~\n"
        "HL*1**20*1~\n"
        "NM1*PR*2*BLUEQUARRY INSURANCE*****PI*ZZBLUEQU~\n"
        "HL*2*1*21*1~\n"
        "NM1*1P*2*EXAMPLE SPECIALTY CLINIC*****XX*1234567893~\n"
        "HL*3*2*22*0~\n"
        "TRN*1*000000007*9123456789~\n"
        "NM1*IL*1*FOXGLOVESON*YARA****MI*PEU28965443~\n"
        "DMG*D8*19421127~\n"
        "DTP*291*D8*20261219~\n"
        "EQ*30~\n"
        "SE*13*0001~\n"
        "GE*1*7~\n"
        "IEA*1*000000007~\n")


# The sample 270 in the CMS HETS 270/271 companion guide v14.0, appendix A, with its Medicare-only EQ lines left out.
CMS_SAMPLE = """ISA GS ST BHT HL NM1 HL NM1 HL TRN NM1 DMG DTP EQ SE GE IEA""".split()


def test_same_segments_as_the_cms_sample():
    text = x12_270.build(GOOD, DONE, 1, NOW)
    assert [line.split("*")[0] for line in text.splitlines()] == CMS_SAMPLE


def test_every_complete_packet_gives_a_sound_file():
    rows = [r for r in json.loads((generate.PACKETS / "dev.answers.json").read_text())
            if not r["missing"] and not r["planted"]]
    assert len(rows) > 50
    for n, r in enumerate(rows, 1):
        assert x12_270.problems(x12_270.build(r["values"], DONE, n, NOW)) == []


def test_only_what_eligibility_needs():
    text = x12_270.build(GOOD, DONE, 1, NOW)
    for left_out in ["M54", "FACET", "1356609812"]:
        assert left_out not in text.upper()


def test_incomplete_referral_gets_no_file():
    with pytest.raises(x12_270.NotReady):
        x12_270.build(GOOD, {"complete": False}, 1, NOW)
    for f in x12_270.NEEDED:
        with pytest.raises(x12_270.NotReady):
            x12_270.build(GOOD | {f: None}, DONE, 1, NOW)
    with pytest.raises(x12_270.NotReady):
        x12_270.build(GOOD | {"payer": "Some Other Plan"}, DONE, 1, NOW)


def test_separators_in_a_name_cannot_break_the_file():
    text = x12_270.build(GOOD | {"patient_name": "Yara Fox~GE*1*9~"}, DONE, 1, NOW)
    assert "NM1*IL*1*FOX GE 1 9*YARA****MI*" in text


@pytest.mark.parametrize("old,new,why", [("*T*:", "*P*:", "test"), ("SE*13", "SE*12", "count"),
                                         ("IEA*1*000000001", "IEA*1*000000002", "control"),
                                         ("DMG*D8*1942", "DMG*D8*42", "birth"), ("HL*3*2", "HL*3*1", "levels"),
                                         ("EQ*30~\n", "", "order")])
def test_the_checker_catches_damage(old, new, why):
    text = x12_270.build(GOOD, DONE, 1, NOW)
    assert old in text and why in " ".join(x12_270.problems(text.replace(old, new)))


def test_nothing_in_this_feature_can_send():
    """The only network calls in src/referrals go to the NPI registry and to the model on this computer."""
    here = DATA.parents[1] / "src" / "referrals"
    users = {p.name for p in here.glob("*.py") if re.search(r"urllib\.request|http\.client|socket|requests|smtplib|ftplib"
                                                            r"|httpx|paramiko", p.read_text())}
    assert users == {"npi.py", "fetch_practices.py", "vision_reader.py"}


def test_prior_auth_says_likely_never_required():
    said = {s: prior_auth.check(s) for s, _ in SERVICES}
    assert said["Upper eyelid blepharoplasty"]["basis"] == "cms"
    assert said["MRI of the lumbar spine"]["basis"] == "illustrative"
    assert said["Rhinoplasty evaluation"]["result"] == "no rule matched"       # a visit, not the operation
    assert "likely then" in said["Rhinoplasty evaluation"]["say"]
    assert said["Dermatology consultation"]["result"] == "no rule matched"
    assert {x["result"] for x in said.values()} == {"likely", "no rule matched"}
    assert not any("required" in x["say"].lower() for x in said.values())
    assert prior_auth.check(None)["result"] == "no rule matched"


def test_cms_rules_are_the_eight_on_the_cms_page():
    assert sum(r["basis"] == "cms" for r in prior_auth.rules()) == 8
    assert all(r["basis"] in ("cms", "illustrative") and r["source"] for r in prior_auth.rules())
