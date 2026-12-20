import pytest


@pytest.fixture(autouse=True)
def keep_readings(monkeypatch):
    """Tests read invented packets only, so reading results may be cached on disk."""
    monkeypatch.setenv("REFERRALS_CACHE", "1")
