"""Tests run on invented data only. No test reads production data."""
import copy
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ["ARBITER_MODE"] = "sim"
os.environ["ARBITER_DB"] = ":memory:"
os.environ["ARBITER_NO_SEED"] = "1"
os.environ["ARBITER_DEMO_DAYS"] = "0"      # the small labelled set; the played history has its own test

import pytest  # noqa: E402

from core.config import Config, effective  # noqa: E402
from core.log import set_setting  # noqa: E402
from core.platform import get_platform  # noqa: E402
from core.store import SqliteStore  # noqa: E402


class World:
    """A fresh invented workspace: sources loaded, intake run. With `copied`, one whose board was worked is made once in a
    process and every other like it starts as a copy of it: the same rows, in a store of its own. Not for a test that changes
    or watches how a board is worked."""
    _made: dict = {}

    def __init__(self, reruns=False, outbound=False, investigate=False, path=":memory:", copied=False):
        from core import util
        self.base = Config.load()
        kind, plain = (reruns, outbound), copied and investigate and path == ":memory:" and not util._CLOCK_OFFSET
        if plain and kind in self._made:
            db, kept = self._made[kind]
            self.store = SqliteStore(path)
            db.backup(self.store._db)
            self.__dict__.update(copy.deepcopy(kept))
            return
        self._make(reruns, outbound, investigate, path)
        if plain:
            db = sqlite3.connect(":memory:", check_same_thread=False)
            self.store._db.backup(db)
            self._made[kind] = db, copy.deepcopy({k: v for k, v in self.__dict__.items() if k not in ("store", "base")})

    def _make(self, reruns, outbound, investigate, path):
        from fixtures.generate import seed
        from intake import pipeline as intake
        self.store = SqliteStore(path)
        self.store.ensure_schema()
        self.data = seed(self.store, self.base)
        self.intake = intake.run(self.store, self.base)
        self.flags(reruns=reruns, outbound=outbound)
        if reruns:
            set_setting(self.store, "budget", {"rerun_spend_cap_per_day": 5000}, "test")
        if investigate:
            self.investigate()

    @property
    def cfg(self):
        return effective(self.base, self.store)

    @property
    def platform(self):
        return get_platform(self.cfg, self.store)

    def flags(self, **flags):
        from core.log import setting
        over = setting(self.store, "features", {}) or {}
        over.update(flags)
        set_setting(self.store, "features", over, "test")

    def investigate(self):
        from core import benchmark, pipeline
        benchmark.harvest(self.store, self.cfg, self.platform)
        return pipeline.run(self.store, self.base, self.platform)

    def verdict(self, case_id):
        from core import approvals
        return approvals.current_verdict(self.store, case_id)

    def labelled(self):
        """(case, expected, verdict) for every case whose first turn carries a label."""
        out = []
        for case in self.store.select("cases"):
            e = self.data["expected"].get(case["turn_id"])
            if e:
                out.append((case, e, self.verdict(case["case_id"])))
        return out

    def case_for(self, scenario, index=0):
        ids = [t for t, e in self.data["expected"].items() if e["scenario"] == scenario]
        cases = [c for c in self.store.select("cases", order="opened_at asc") if c["turn_id"] in ids]
        return cases[index]

    def approve_all(self, case_id, who="approver@example.invalid", reason="Proof reviewed and the draft is correct."):
        """Approve everything waiting for a case until nothing more arrives."""
        from core import approvals, pipeline
        for _ in range(4):
            waiting = [f for f in self.store.select("fixes", {"case_id": case_id, "state": "awaiting_approval"}) if f["type"] != "recall_notice"]
            if not waiting:
                break
            for f in waiting:
                approvals.decide(self.store, self.base, self.platform, f["fix_id"], who, "approved", reason)
            pipeline.carry_on(self.store, self.base, self.platform, case_id)
        return self.store.get("cases", case_id)


@pytest.fixture()
def cfg():
    return Config.load()


@pytest.fixture()
def store():
    s = SqliteStore(":memory:")
    s.ensure_schema()
    return s


@pytest.fixture()
def make_world():
    return lambda *a, **k: World(*a, **{"copied": True, **k})


@pytest.fixture(scope="session")
def stage1():
    """Intake only. Shared by tests that do not change it."""
    return World()


@pytest.fixture(scope="session")
def stage2():
    """Verdicts with reruns and outbound off, exactly as shipped. Read-only tests."""
    return World(investigate=True, copied=True)


@pytest.fixture(scope="session")
def stage3():
    """Reruns on, outbound off. Read-only tests."""
    return World(reruns=True, investigate=True, copied=True)
