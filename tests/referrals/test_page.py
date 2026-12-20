"""The review page, driven as a person would use it."""

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest                               # noqa: E402

from src.referrals import npi                                            # noqa: E402
from src.referrals import store as st                                    # noqa: E402
from src.referrals.invent import DATA                                    # noqa: E402
from tests.referrals.test_checks import REPLY                            # noqa: E402

PAGE = str(DATA.parents[1] / "dashboard" / "referrals.py")


@pytest.fixture
def page(tmp_path, monkeypatch):
    monkeypatch.setenv("REFERRALS_KEY", st.new_key())
    monkeypatch.setattr(st.Store.__init__, "__defaults__", (tmp_path / "r.db", *st.Store.__init__.__defaults__[1:]))
    monkeypatch.setattr(npi.Registry.__init__, "__defaults__",
                        (tmp_path / "npi.json", lambda n: {"results": [dict(REPLY["results"][0], number=n)]},
                         npi.Registry.__init__.__defaults__[2]))
    return AppTest.from_file(PAGE, default_timeout=90).run()


def test_read_correct_approve_and_open_the_270(page):
    assert not page.exception and len(page.sidebar.text_input) == 1 and not page.get("file_uploader")
    page.sidebar.text_input[0].set_value("Test Reviewer").run()
    page.sidebar.selectbox[0].set_value("dev-003.pdf")
    page.sidebar.button[0].click().run()
    assert not page.exception
    next(b for b in page.button if b.label.startswith("I compared")).click().run()
    assert not page.exception and "Saved" in page.success[0].value
    approve = [b for b in page.button if b.label == "Approve"]
    assert len(approve) == 2 and not [b for b in page.button if b.label.startswith("Open ")]
    approve[-1].click().run()
    assert not page.exception and "nothing was sent" in page.success[0].value
    next(b for b in page.button if b.label.startswith("Open ")).click().run()
    assert not page.exception and "ST*270*0001*005010X279A1~" in page.code[0].value


def test_without_a_key_it_explains(monkeypatch):
    monkeypatch.delenv("REFERRALS_KEY", raising=False)
    at = AppTest.from_file(PAGE, default_timeout=60).run()
    assert not at.exception and "REFERRALS_KEY" in at.error[0].value
