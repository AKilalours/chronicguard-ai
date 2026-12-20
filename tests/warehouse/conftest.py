import pytest

from src.warehouse import landing
from src.warehouse.load import DuckWarehouse, load
from src.warehouse.synthea import SAMPLE


@pytest.fixture(scope="session")
def landed(tmp_path_factory):
    """The 25 committed patients, read once for all tests."""
    folder = tmp_path_factory.mktemp("landing")
    landing.write(SAMPLE, folder, workers=2)
    return folder


@pytest.fixture
def loaded(landed):
    wh = DuckWarehouse(":memory:")
    load(wh, landed)
    yield wh
    wh.close()
