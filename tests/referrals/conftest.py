import sys

import pytest


@pytest.fixture(autouse=True)
def keep_readings(monkeypatch):
    """Tests read invented packets only, so reading results may be cached on disk."""
    monkeypatch.setenv("REFERRALS_CACHE", "1")


@pytest.fixture(autouse=True)
def same_main_module(monkeypatch):
    """The page test tool leaves the page registered as __main__, and worker processes started later would run it."""
    monkeypatch.setitem(sys.modules, "__main__", sys.modules["__main__"])
