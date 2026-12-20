"""NPI and diagnosis checks. The registry is never called: replies are in its own format, written here."""

import urllib.error

import pytest

from src.referrals import checks, icd10
from src.referrals.npi import Registry

GOOD = "1356609812"
REPLY = {"result_count": 1, "results": [{
    "number": GOOD, "enumeration_type": "NPI-2",
    "basic": {"status": "A", "organization_name": "REGIONAL MEDICAL SERVICES",
              "authorized_official_last_name": "PERSON", "authorized_official_telephone_number": "5550100"},
    "addresses": [{"address_purpose": "LOCATION", "city": "ANAHEIM", "state": "CA"}],
    "taxonomies": [{"primary": True, "desc": "Clinic/Center"}]}]}


class Fake:
    def __init__(self, reply):
        self.reply, self.calls = reply, 0

    def __call__(self, npi):
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_registered_and_cached(tmp_path):
    fake, now = Fake(REPLY), [0.0]
    r = Registry(tmp_path / "npi.json", fake, lambda: now[0])
    assert r.check(GOOD)["status"] == "registered"
    assert r.check(GOOD)["cached"] and fake.calls == 1
    assert Registry(tmp_path / "npi.json", fake, lambda: now[0]).check(GOOD)["cached"]        # kept on disk
    now[0] = 31 * 86400
    assert not r.check(GOOD)["cached"] and fake.calls == 2


def test_the_official_behind_an_organization_is_not_kept(tmp_path):
    Registry(tmp_path / "npi.json", Fake(REPLY)).check(GOOD)
    assert "PERSON" not in (tmp_path / "npi.json").read_text()


def test_bad_check_digit_is_invalid_without_a_call(tmp_path):
    fake = Fake(REPLY)
    assert Registry(tmp_path / "n.json", fake).check("1356609813")["status"] == "invalid" and fake.calls == 0


def test_not_found(tmp_path):
    r = Registry(tmp_path / "n.json", Fake({"result_count": 0, "results": []}))
    assert r.check("1999999984")["status"] == "not_found"


@pytest.mark.parametrize("trouble", [urllib.error.URLError("down"), TimeoutError(), {"Errors": [{"number": "x"}]},
                                     ConnectionResetError()])
def test_registry_down_is_could_not_check_never_invalid(tmp_path, trouble):
    r = Registry(tmp_path / "n.json", Fake(trouble))
    assert r.check(GOOD)["status"] == "could_not_check"
    assert not (tmp_path / "n.json").exists()               # trouble is not remembered as an answer
    got = checks.run({"referring_npi": GOOD, "diagnosis_codes": ["I10"], "signature_present": True}, r)
    assert not got["problems"] and not got["complete"]


@pytest.mark.parametrize("code,status", [("I10", "valid"), ("M54.16", "valid"), ("m5416", "valid"),
                                         ("M54.5", "invalid"), ("E11", "invalid"), ("Z99.999", "invalid"),
                                         ("I10.5", "invalid")])
def test_codes(code, status):
    assert icd10.check(code)["status"] == status


def test_list_is_the_whole_cms_file():
    assert len(icd10.codes()) == 98403
    assert "longer code" in icd10.check("E11")["why"]


def test_missing_items_are_listed(tmp_path):
    got = checks.run({"patient_name": "A B", "signature_present": False, "diagnosis_codes": []},
                     Registry(tmp_path / "n.json", Fake(REPLY)))
    assert got["missing"] == ["patient_dob", "referring_npi", "diagnosis_codes", "requested_service",
                              "insurance_id", "payer", "signature_present"]
