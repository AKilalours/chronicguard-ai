"""Reading eligibility answers. The CMS sample is the only file here that this project did not write."""

from datetime import date
from pathlib import Path

import pytest

from src.referrals import stall
from src.referrals.x12_271 import ACTIVE, INACTIVE, UNKNOWN, Unreadable, check, coverage, parse

SAMPLE = (Path(__file__).resolve().parents[2] / "data" / "eligibility" / "cms_sample_271.txt").read_text()
DAY = date(2026, 11, 2)


def answer(*body, count=0, end=True):
    segs = ["ISA*00*          *00*          *ZZ*TEST           *ZZ*CLINIC         *261102*0900*^*00501*000000007*0*T*:",
            "GS*HB*TEST*CLINIC*20261102*0900*7*X*005010X279A1", "ST*271*0001*005010X279A1", "BHT*0022*11*R*20261102*0900",
            "NM1*PR*2*SIMULATED PAYER*****PI*TEST", "TRN*2*000000007*9123456789", "NM1*IL*1*DOE*JO****MI*M1", *body]
    segs += [f"SE*{len(segs) - 2 + 1 + count}*0001", "GE*1*7", "IEA*1*000000007"] if end else []
    return "~\n".join(segs) + "~\n"


# ---- the CMS sample, against answers read by hand before the parser was written (docs/decisions.md, entry 10)
def test_cms_sample_header():
    a = parse(SAMPLE, counts=False)
    assert (a.payer, a.member_id, a.name, a.birth_date) == ("CMS", "1EG4TE5MK73", "FNAME LNAME", "1940-04-01")
    assert a.authorization_items() == ["HC 15820"] and not a.rejects


@pytest.mark.parametrize("day,want", [((2025, 12, 31), ACTIVE), ((2024, 1, 5), INACTIVE), ((2024, 1, 8), INACTIVE),
                                      ((2024, 1, 9), ACTIVE), ((2024, 3, 10), ACTIVE), ((2023, 12, 31), UNKNOWN),
                                      ((2026, 1, 1), UNKNOWN)])
def test_cms_sample_coverage(day, want):
    said, why = coverage(parse(SAMPLE, counts=False), date(*day))
    assert said == want
    assert day != (2025, 12, 31) or why == "covered under MA, MB"


def test_cms_sample_has_a_wrong_count_and_is_refused_by_default():
    with pytest.raises(Unreadable, match="count"):
        parse(SAMPLE)


# ---- never "inactive" without a clear answer
@pytest.mark.parametrize("body,why", [
    (["AAA*N**72*C"], "member ID"), (["AAA*N**71*C"], "birth date"), (["AAA*Y**42*R"], "system"), (["AAA*N**ZZ*C"], "code ZZ"),
    (["AAA*N**72*C", "EB*6**30"], "rejected"),              # a reject beats whatever else is in the file
    (["EB*5**30"], "pending"), (["EB*8**30"], "pending"), (["EB*6**35"], "does not say"), (["EB*C**30***23*500"], "does not say"),
    ([], "does not say"), (["EB*1**30", "DTP*291*D8*20270101"], "do not include"), (["DTP*291*D8*20261001", "EB*6**30"], "other dates"),
    (["EB*1**30", "DTP*291*D8*20261340"], "does not exist"),
])
def test_could_not_check(body, why):
    said, reason = check(answer(*body), DAY, "000000007", "M1")
    assert said == UNKNOWN and why in reason


def test_someone_elses_or_a_broken_answer():
    good = answer("EB*6**30")
    assert check(good, DAY, "000000007", "M1")[0] == INACTIVE
    assert check(good, DAY, "000000008", "M1")[0] == check(good, DAY, "000000007", "M2")[0] == UNKNOWN
    assert check(None, DAY)[0] == check("", DAY)[0] == check("hello", DAY)[0] == UNKNOWN
    assert check(answer("EB*6**30", count=1), DAY)[0] == check(answer("EB*6**30", end=False), DAY)[0] == UNKNOWN


def test_cut_anywhere_is_never_inactive():
    good = answer("EB*1**30", "DTP*291*D8*20200101", "EB*6**30", "DTP*307*RD8*20261101-20261105").rstrip()
    assert check(good, DAY)[0] == INACTIVE
    assert {check(good[:n], DAY)[0] for n in range(len(good))} == {UNKNOWN}


@pytest.mark.parametrize("body,want", [
    (["EB*1**30"], ACTIVE), (["EB*1**35^30*HM"], ACTIVE), (["EB*1**30", "EB*6**35"], ACTIVE),
    (["EB*1**30", "DTP*291*RD8*20260101-20261102"], ACTIVE), (["EB*1**30", "DTP*291*RD8*20260101-20261101"], INACTIVE),
    (["EB*1**30", "DTP*291*RD8*20250101-20251231", "EB*1**30", "DTP*291*D8*20260101"], ACTIVE),
    (["EB*6**30*MA", "EB*1**30*MB"], ACTIVE),
])
def test_active_and_inactive(body, want):
    assert check(answer(*body), DAY, "000000007", "M1")[0] == want


# ---- why a referral is stuck
ROW = {"missing_items": None, "wrong_codes": None, "npi_status": "registered", "prior_auth": "no rule matched"}


@pytest.mark.parametrize("change,coverage_says,main,count", [
    ({}, ACTIVE, stall.READY, 0), ({}, None, stall.READY, 0), ({}, INACTIVE, stall.ENDED, 1), ({}, UNKNOWN, stall.NO_ANSWER, 1),
    ({"prior_auth": "likely"}, ACTIVE, stall.AUTH, 1), ({"prior_auth": "likely"}, INACTIVE, stall.ENDED, 2),
    ({"missing_items": "payer", "prior_auth": "likely"}, None, stall.MISSING, 2), ({"wrong_codes": "I1O"}, INACTIVE, stall.MISSING, 2),
    ({"npi_status": "not_found"}, ACTIVE, stall.MISSING, 1),
])
def test_stuck_reasons(change, coverage_says, main, count):
    r = stall.classify(ROW | change, coverage_says)
    assert r["main"] == main and len(r["reasons"]) == count


def test_wording():
    text = str([stall.classify(ROW | {"prior_auth": "likely"}, c) for c in (UNKNOWN, None)])
    assert "required" not in text and "inactive" not in text and "coverage not asked" in text
