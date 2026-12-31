"""One invented company in a file, with reruns and outbound on. Every trial starts from its own copy."""
import logging

import pytest

from conftest import World
from core import benchmark, breaker, util
from tests.reliability import harness as H


@pytest.fixture(scope="session")
def board(tmp_path_factory):
    """(path of the store file, the labels): 46 cases opened by intake and not worked yet."""
    path = tmp_path_factory.mktemp("board") / "world.db"
    w = World(reruns=True, outbound=True, path=str(path))
    benchmark.harvest(w.store, w.cfg, w.platform)
    w.store._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    w.store._db.close()
    H.START[:] = [util.now()]
    return path, w.data["expected"]


@pytest.fixture()
def world():
    return World(reruns=True, outbound=True)


@pytest.fixture(autouse=True)
def quiet():
    """Thousands of injected failures would each write a log line. Breakers opened by one test do not reach the next."""
    logger = logging.getLogger("arbiter.failure")
    before, logger.disabled = logger.disabled, True
    yield
    logger.disabled = before
    breaker.forget()
