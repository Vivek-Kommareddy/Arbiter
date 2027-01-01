import pytest

from core import util


@pytest.fixture(autouse=True)
def clock_back():
    yield
    util.set_now(None)
