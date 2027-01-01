"""When a service is left alone, for how long, who tries it again, and what is told. The settings are 5 failures, 60 and 900 seconds."""
from datetime import timedelta

import pytest

from core import breaker, util
from core.platform import Unavailable
from tests.behaviour.desk import Board

DEP = "genie_one"


@pytest.fixture
def b():
    b = Board()
    breaker.forget(), breaker.use(b.store, b.cfg)
    yield b
    breaker.forget()


def fail(n=1, b=None, **apart):
    for _ in range(n):
        breaker.record(DEP, False)
        b and b.later(**apart)


def row(b):
    return b.store.get("breakers", DEP)


def another(b):
    """What a second worker sees: another thread's probe is not its own."""
    breaker.forget(), breaker._of(b.store).read(fresh=True), breaker.use(b.store)


def test_five_in_a_row_open_it(b):
    fail(4)
    assert breaker.allow(DEP) and breaker.status(b.store) == {} and row(b)["failures"] == 4 and not b.alerts() and breaker.allow("models")
    fail()
    st = breaker.status(b.store)[DEP]
    assert not breaker.allow(DEP) and breaker.allow("models") and (st["state"], st["failures"], st["since"], st["due"]) == ("open", 5, util.iso(), False) and st["next_try"] == util.iso(util.now() + timedelta(seconds=60))
    assert [a["detail"] for a in b.log("breaker.opened", DEP)] == [{"failures": 5, "same_outage": False}] and [(a["subject"], "Genie One" in a["message"]) for a in b.alerts("dependency_down")] == [(DEP, True)]
    fail(3)
    assert row(b)["failures"] == 5 and len(b.alerts()) == 1, "calls that were already under way say nothing new"


def test_an_answer_starts_the_count_again(b):
    fail(4), breaker.record(DEP, True)
    assert row(b)["failures"] == 0 and row(b)["reason"] is None
    fail(4)
    assert breaker.allow(DEP)
    fail()
    assert not breaker.allow(DEP)


@pytest.mark.parametrize("n, minutes, opens", [(3, 7.5, True), (3, 7.4, False), (2, 30, False), (4, 4, False), (4, 5, True)])
def test_few_failures_over_a_quarter_of_an_hour_are_an_outage_too(b, n, minutes, opens):
    fail(n, b, minutes=minutes)
    assert (DEP in breaker.status(b.store)) is opens


def test_one_caller_tries_it_again_and_it_answers(b):
    b.add("work", kind="advance", subject="case_1", state="queued", waiting_on=DEP), b.add("work", kind="advance", subject="case_2", state="queued", waiting_on="models")
    fail(5), b.later(seconds=59)
    assert not breaker.allow(DEP)
    b.later(seconds=1)
    assert breaker.status(b.store)[DEP]["due"] and breaker.allow(DEP) and breaker.allow(DEP) and row(b)["state"] == "half_open", "the one that tries may go on"
    another(b)
    assert not breaker.allow(DEP), "nobody else"
    breaker.record(DEP, True)
    assert row(b)["state"] == "half_open", "only the test call says how it went"
    b.later(minutes=breaker.PROBE_MINUTES)
    assert breaker.allow(DEP), "a test that never came back is given up"
    breaker.record(DEP, True)
    assert breaker.status(b.store) == {} and (row(b)["failures"], row(b)["open_until"]) == (0, None) and [a["detail"] for a in b.log("breaker.closed", DEP)] == [{"minutes": 16.0, "released": 1}] and [w["waiting_on"] for w in b.store.select("work", order="work_id")] == [None, "models"]


def test_the_pause_doubles_up_to_a_quarter_of_an_hour(b):
    fail(5)
    pauses = []
    for _ in range(7):
        seconds = (util.parse_ts(row(b)["open_until"]) - util.now()).total_seconds()
        pauses.append(seconds)
        b.later(seconds=seconds - 1)
        assert not breaker.allow(DEP)
        b.later(seconds=1)
        assert breaker.allow(DEP)
        fail()
    assert pauses == [60, 120, 240, 480, 900, 900, 900] and len(b.alerts()) == 1 and len(b.log("breaker.opened")) == 1


@pytest.mark.parametrize("minutes, alerts", [(119, 1), (121, 2)])
def test_a_service_that_comes_and_goes_is_one_outage(b, minutes, alerts):
    fail(5), b.later(seconds=60), breaker.allow(DEP), breaker.record(DEP, True), b.later(minutes=minutes), fail(5)
    assert len(b.alerts()) == alerts and [a["detail"]["same_outage"] for a in b.log("breaker.opened")] == [False, alerts == 1]


def test_failures_are_counted_over_all_workers(b):
    for _ in range(5):
        fail(), another(b)
    assert not breaker.allow(DEP)


def test_while_the_store_is_away_too(b, monkeypatch):
    get = b.store.get
    monkeypatch.setattr(b.store, "get", lambda *a, **k: (_ for _ in ()).throw(Unavailable("store")))
    fail(4)
    monkeypatch.setattr(b.store, "get", get)
    assert row(b) is None
    fail()
    assert DEP in breaker.status(b.store) and row(b)["failures"] == 5
    b.later(minutes=2)
    monkeypatch.setattr(b.store, "claim", lambda *a, **k: (_ for _ in ()).throw(Unavailable("store")))
    assert not breaker.allow(DEP), "without the store nobody knows who tries"


def test_what_an_answer_forgets_was_never_written(b, monkeypatch):
    get = b.store.get
    monkeypatch.setattr(b.store, "get", lambda *a, **k: (_ for _ in ()).throw(Unavailable("store")))
    fail(4), breaker.record(DEP, True)
    monkeypatch.setattr(b.store, "get", get)
    fail()
    assert row(b)["failures"] == 1


def test_closing_all_of_them(b):
    fail(5), [breaker.record("models", False) for _ in range(2)]
    assert breaker.reset(b.store, "after restore") == 1 and breaker.status(b.store) == {} and [r["failures"] for r in b.store.select("breakers")] == [0, 0] and breaker.allow(DEP) and breaker.reset(b.store, "again") == 0
    assert "after restore" in row(b)["reason"]


def test_without_a_store_everything_may_be_called():
    breaker.forget()
    n = breaker.recorded("zz")
    breaker.record("zz", False), breaker.record("zz", True)
    assert breaker.allow("zz") and breaker.recorded("zz") == n + 2


def test_the_settings_are_read(b):
    class Cfg:
        get = staticmethod(lambda k, d=None: {"breaker.failures": 2, "breaker.open_seconds": 10, "breaker.max_open_seconds": 15}.get(k, d))
    breaker.use(b.store, Cfg)
    fail(2)
    assert not breaker.allow(DEP)
    b.later(seconds=10)
    assert breaker.allow(DEP)
    fail(), b.later(seconds=14)
    assert not breaker.allow(DEP) and breaker.allow("x") and not b.later(seconds=1) is None and breaker.allow(DEP)
    with pytest.raises(breaker.Open) as e:
        raise breaker.Open("models")
    assert e.value.dependency == "models" and e.value.not_called and isinstance(e.value, Unavailable)
