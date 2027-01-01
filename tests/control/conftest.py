"""Fixtures shared by the proofs of who may do what. Invented data only."""
import pytest

from conftest import World
from control.people import Api


@pytest.fixture(autouse=True)
def fresh_rates():
    from app.backend import guard
    from core import log
    guard.RATES.buckets.clear()
    log._refused.clear()


@pytest.fixture()
def world():
    return World(investigate=True, copied=True)


@pytest.fixture()
def api(world):
    a = Api(world.store)
    a.world = world
    yield a
    a.close()


@pytest.fixture(scope="module")
def shared():
    """One world for tests that leave it usable for the next one."""
    w = World(investigate=True, copied=True)
    a = Api(w.store)
    a.world = w
    yield a
    a.close()
