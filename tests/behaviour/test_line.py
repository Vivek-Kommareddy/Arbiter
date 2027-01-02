"""The work queue and the cases on it: one worker per case, in the right order, and nothing lost when something fails."""
import math
import random

import pytest

from board import cases, grants
from board.schema import TABLES
from core import breaker, queue, util
from core.config import Config
from core.platform import LostLease, Unavailable
from core.store import WriteConflict
from tests.behaviour.desk import Board


def board(**q):
    b = Board()
    b.cfg = Config({**b.cfg.data, "queue": {**b.cfg.data["queue"], **q}})
    breaker.use(b.store, b.cfg)
    return b


def row(b, subject="c1", kind="advance"):
    return b.store.get("work", queue.work_id(kind, subject))


def put(b, subject="c1", kind="advance", priority=1.0, **now):
    queue.enqueue(b.store, kind, subject, priority)
    if now:
        b.store.update("work", {"work_id": queue.work_id(kind, subject)}, now)
    return row(b, subject, kind)


def take(b, want=1, worker="w1"):
    return queue.claim(b.store, b.cfg, worker, want)


def work(b, handler, **kw):
    return queue.work(b.store, b.cfg, b.target, handler, **kw)


def fail(error):
    def handler(item):
        raise error
    return handler


# ---- arming --------------------------------------------------------------------------------------------------
def test_asking_twice_is_asking_once():
    b = board()
    assert queue.enqueue(b.store, "advance", "c1", 3) == "advance:c1" and queue.enqueue(b.store, "advance", "c1", 9) is None and b.store.count("work") == 1
    w = row(b)
    assert (w["state"], w["priority"], w["attempts"], w["created_at"], w["kind"], w["subject"]) == ("queued", 3.0, 0, util.iso(), "advance", "c1")
    for state, again in (("leased", None), ("done", "advance:c1"), ("dead", "advance:c1")):
        b.store.update("work", {}, {"state": state, "attempts": 3, "error": "x", "error_ref": "r", "waiting_on": "models", "result": "r", "not_before": "2030-01-01T00:00:00.000Z"})
        assert queue.enqueue(b.later().store, "advance", "c1", 5) == again
    w = row(b)
    assert (w["state"], w["attempts"], w["error"], w["error_ref"], w["waiting_on"], w["result"], w["not_before"], w["priority"], w["created_at"]) == ("queued", 0, None, None, None, None, None, 5.0, util.iso())
    assert queue.enqueue(b.store, "advance", "c2", None) and row(b, "c2")["priority"] == 0


def test_two_workers_that_fill_the_line_at_once(monkeypatch):
    """The one that comes second adds nothing, and says so."""
    b = board()
    b.case("act", case_id="c1"), b.case("act", case_id="c2")
    b.add("work", kind="advance", subject="c1", state="done", seen="old")

    def too_late(*x):
        raise WriteConflict("somebody else was filling")
    monkeypatch.setattr(b.store, "insert_absent", too_late)
    assert queue.fill(b.store, ("act",)) == 1 and [w["state"] for w in b.store.select("work")] == ["queued"]


def test_only_a_case_that_changed_is_worked_again():
    b = board()
    for i, state in enumerate(("open", "act", "review", "learn")):
        b.case(state, case_id=f"c{i}", priority=i)
    steps = ("open", "act")
    assert queue.fill(b.store, steps) == 2 and queue.fill(b.store, steps) == 0 and {w["subject"]: w["priority"] for w in b.store.select("work")} == {"c0": 0, "c1": 1}
    seen = f"act@{b.store.get('cases', 'c1')['updated_at']}"
    for state, left in (("done", 0), ("dead", 0), ("leased", 0)):
        b.store.update("work", {"subject": "c1"}, {"state": state, "seen": seen})
        assert queue.fill(b.store, steps) == left
    b.later()
    b.store.update("cases", {"case_id": "c1"}, {"updated_at": util.iso()})
    assert queue.fill(b.store, steps) == 0, "somebody is working on it"
    for state in ("done", "dead"):
        b.store.update("work", {"subject": "c1"}, {"state": state, "seen": seen})
        assert queue.fill(b.store, steps) == 1 and row(b)["state"] == "queued"
    b.store.update("work", {"subject": "c1"}, {"state": "done", "seen": None})
    assert queue.fill(b.store, steps) == 1 and queue.fill(Board().store, steps) == 0


# ---- the order -------------------------------------------------------------------------------------------------
def test_cases_go_first_then_the_important_then_the_old():
    b, rng = board(), random.Random(3)
    want = []
    for i in range(30):
        kind, priority, hours = rng.choice(["advance", "advance", "sentinel_check"]), rng.choice([0, 0.5, 1, 2, 8, 100]), rng.randrange(0, 12)
        w = put(b, f"c{i:02}", kind, priority, created_at=util.ago(hours=hours))
        want.append((kind, -(math.log2(max(priority, 0.01)) + hours), w["work_id"]))
    assert [w["work_id"] for w in queue.ready(b.store, 50)] == [w for _, _, w in sorted(want)]
    top = queue.ready(b.store, 3)
    assert len(top) == 3 and top[0]["work_id"] == sorted(want)[0][2], "the oldest are looked at even where more important ones fill the page"


def test_an_old_row_is_found_behind_many_important_ones():
    b = board()
    put(b, "old", priority=1, created_at=util.ago(hours=20))
    for i in range(10):
        put(b, f"new{i}", priority=50)
    assert queue.ready(b.store, 4)[0]["subject"] == "old"


@pytest.mark.parametrize("now, ready", [({}, True), ({"not_before": 0}, True), ({"not_before": 1}, False), ({"state": "leased"}, False), ({"state": "done"}, False), ({"waiting_on": "models"}, False)])
def test_what_may_run_now(now, ready):
    b = board()
    if "not_before" in now:
        now = {"not_before": util.iso(util.now() + util.timedelta(seconds=now["not_before"]))}
    put(b, **now)
    assert bool(queue.ready(b.store, 5)) is ready


def test_one_row_goes_ahead_as_the_test_when_an_outage_may_be_over():
    b = board()
    for i in range(3):
        put(b, f"c{i}", priority=i, waiting_on="models")
    b.add("breakers", dependency="models", state="open", failures=5, open_until=util.iso(util.now() + util.timedelta(seconds=30)), changed_at=util.iso())
    b.store.__dict__.pop("_breakers", None)
    breaker.use(b.store, b.cfg)
    assert queue.ready(b.store, 5) == []
    b.later(seconds=31)
    b.store.__dict__.pop("_breakers", None)
    breaker.use(b.store, b.cfg)
    assert [w["subject"] for w in queue.ready(b.store, 5)] == ["c2"]


# ---- holding a case ----------------------------------------------------------------------------------------------
def test_a_row_is_held_by_one_worker():
    b = board(lease_seconds=100)
    for i in range(3):
        put(b, f"c{i}", waiting_on=None)
    first = take(b, 2)
    assert len(first) == 2 and {w["state"] for w in first} == {"leased"} and {w["attempts"] for w in first} == {1} and {w["lease_until"] for w in first} == {util.iso(util.now() + util.timedelta(seconds=100))}
    assert all(w["lease_owner"].startswith("w1:") for w in first) and len({w["lease_owner"] for w in first}) == 2
    rest = take(b, 5, "w2")
    assert len(rest) == 1 and take(b) == [] and {w["subject"] for w in first + rest} == {"c0", "c1", "c2"}


@pytest.mark.parametrize("error", [None, WriteConflict("x")])
def test_who_loses_the_race_has_nothing(error):
    b = board()
    put(b)
    update = b.store.update

    def first(table, where, values):
        if values.get("state") == "leased":
            update(table, where, {**values, "lease_owner": "other"})
            if error:
                raise error
        else:
            return update(table, where, values)
    b.store.update = first
    assert take(b) == [] and row(b)["lease_owner"] == "other" and queue.claim_one(b.store, b.cfg, "w", "advance:c1") is None


def test_one_named_row():
    b = board(lease_seconds=60)
    put(b, attempts=3)
    w = queue.claim_one(b.store, b.cfg, "inline", "advance:c1")
    assert w["lease_owner"].startswith("inline:") and w["attempts"] == 1 and w["lease_until"] == util.iso(util.now() + util.timedelta(seconds=60)) and queue.claim_one(b.store, b.cfg, "inline", "advance:c1") is None and queue.claim_one(b.store, b.cfg, "x", "advance:gone") is None


def test_a_lease_is_renewed_by_its_holder_alone(monkeypatch):
    b = board(lease_seconds=120)
    put(b)
    item, = take(b)
    queue.renew(b.store if b.later() else None, b.cfg, item)
    assert row(b)["lease_until"] == util.iso(util.now() + util.timedelta(seconds=120))
    clock = [1000.0]
    monkeypatch.setattr(queue.time, "time", lambda: clock[0])
    beat = queue.heartbeat(b.store, b.cfg, item)
    b.store.update("work", {}, {"lease_owner": "other"})
    clock[0] += 9.9
    beat()          # a twelfth of the lease has not passed
    clock[0] += 0.1
    with pytest.raises(LostLease):
        beat()
    with pytest.raises(LostLease):
        queue.heartbeat(b.store, b.cfg, item)(True)
    for count, lost in ((0, True), (None, True), (1, False)):
        b.store.update = lambda *a, n=count: n
        if lost:
            with pytest.raises(LostLease):
                queue.renew(b.store, b.cfg, item)
        else:
            queue.renew(b.store, b.cfg, item)


def test_a_beat_that_proved_the_lease_rests(monkeypatch):
    b = board(lease_seconds=120)
    put(b)
    item, = take(b)
    clock, calls = [0.0], []
    monkeypatch.setattr(queue.time, "time", lambda: clock[0])
    monkeypatch.setattr(queue, "renew", lambda *a: calls.append(clock[0]))
    beat = queue.heartbeat(b.store, b.cfg, item)
    for clock[0] in (5, 10, 15, 19.9, 20, 21):
        beat()
    assert calls == [10, 20]


# ---- workers that die -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("attempts, state, wait", [(1, "queued", 30), (2, "queued", 60), (3, "queued", 120), (4, "dead", None), (5, "dead", None)])
def test_the_lease_of_a_dead_worker_runs_out(attempts, state, wait):
    b = board()
    case = b.case(case_id="c1")
    put(b, state="leased", attempts=attempts, lease_owner="w1:l", lease_until=util.iso())
    assert queue.reap(b.store, b.cfg) == 0 and row(b)["state"] == "leased", "not before it has run out"
    b.later(seconds=1)
    assert queue.reap(b.store, b.cfg) == 1
    w = row(b)
    assert (w["state"], w["lease_owner"], w["lease_until"], w["error"], w["not_before"]) == (state, None, None, "lease expired", wait and util.iso(util.now() + util.timedelta(seconds=wait)))
    assert b.log("work.lease_expired")[0]["detail"] == {"worker": "w1:l", "attempts": attempts} and len(b.alerts("work_dead")) == (state == "dead") and w["seen"] == (f"act@{case['updated_at']}" if state == "dead" else None)
    if state == "dead":
        assert f"failed {attempts} times" in b.alerts("work_dead")[0]["message"] and b.alerts("work_dead")[0]["message"].startswith("A case") and b.log("work.dead")[0]["detail"] == {"attempts": attempts, "error": "lease expired"}
    assert queue.reap(b.store, b.cfg) == 0


def test_without_settings_the_reaper_keeps_to_four():
    for attempts, state in ((3, "queued"), (4, "dead")):
        b = board(max_attempts=2)
        put(b, state="leased", attempts=attempts, lease_owner="w", lease_until=util.ago(seconds=1))
        queue.reap(b.store)
        assert row(b)["state"] == state


def test_a_row_claimed_again_in_the_meantime_is_left_alone():
    b = board()
    put(b, state="leased", attempts=1, lease_owner="w1", lease_until=util.ago(seconds=1))
    select = b.store.select
    b.store.select = lambda table, *a, **k: [{**w, "lease_owner": "w0"} for w in select(table, *a, **k)]
    n, b.store.select = queue.reap(b.store, b.cfg), select
    assert n == 0 and row(b)["lease_owner"] == "w1" and b.log("work.lease_expired") == []


# ---- what an attempt ends in --------------------------------------------------------------------------------------------
def test_a_finished_attempt_is_recorded():
    b = board()
    case = b.case(case_id="c1")
    put(b)
    seen = f"act@{case['updated_at']}"
    assert work(b, lambda item: ("prove", seen)) == {"prove": 1}
    w, r = row(b), b.store.select("work_runs")[0]
    assert (w["state"], w["result"], w["seen"], w["error"], w["lease_owner"], w["lease_until"], w["attempts"]) == ("done", "prove", seen, None, None, None, 0) and w["duration_ms"] >= 0
    assert (r["work_id"], r["subject"], r["worker"], r["result"], r["attempt"], r["error_ref"]) == ("advance:c1", "c1", "worker-1", "prove", 1, None)


@pytest.mark.parametrize("seen, again", [("the version now", False), ("an older one", True), (None, False)])
def test_a_case_that_changed_meanwhile_is_queued_again(seen, again):
    b = board()
    case = b.case(case_id="c1")
    put(b)
    item, = take(b)
    assert queue.complete(b.store, item, "act", f"act@{case['updated_at']}" if seen == "the version now" else seen, 0, 1) is True
    assert row(b)["state"] == ("queued" if again else "done")
    b.store.update("work", {}, {"state": "leased", "lease_owner": "other"})
    assert queue.complete(b.store, item, "act", None, 0, 1) is False and b.store.count("work_runs") == 1


@pytest.mark.parametrize("kind, waits", [("advance", [30, 60, 120]), ("sentinel_check", [3600, 7200, 14400])])
def test_a_failed_attempt_waits_longer_each_time_and_then_is_set_aside(kind, waits):
    b = board()
    put(b, kind=kind)
    for n, wait in enumerate(waits, 1):
        assert work(b, fail(KeyError("x")), limit=1) == {"failed_queued": 1}
        w = row(b, kind=kind)
        assert (w["attempts"], w["state"], w["error"], w["not_before"], w["seen"]) == (n, "queued", "KeyError", util.iso(util.now() + util.timedelta(seconds=wait)), None) and w["error_ref"]
        assert b.log("work.retry")[-1]["detail"] == {"attempts": n, "error": "KeyError", "error_ref": w["error_ref"], "retry_in_seconds": wait} and b.alerts() == []
        b.later(seconds=wait)
    out = work(b, fail(KeyError("x")))
    assert out == {"failed_dead": 1, **({"checks_set_aside": 1} if kind != "advance" else {})} and row(b, kind=kind)["state"] == "dead" and row(b, kind=kind)["not_before"] is None
    assert b.alerts("work_dead")[0]["message"].startswith("A case failed 4" if kind == "advance" else "A check of a benchmark question failed 4") and [r["result"] for r in b.store.select("work_runs")] == ["failed"] * 4 and queue.set_aside(b.store) == {kind: 1}
    queue.retry(b.store, queue.work_id(kind, "c1"), "ann")
    assert row(b, kind=kind)["state"] == "queued" and b.log("work.requeued")[0]["actor"] == "ann"
    with pytest.raises(ValueError, match="not set aside"):
        queue.retry(b.store, queue.work_id(kind, "c1"), "ann")
    with pytest.raises(ValueError, match="not set aside"):
        queue.retry(b.store, "advance:gone", "ann")


def test_a_case_set_aside_is_not_taken_up_before_it_changes():
    b = board(max_attempts=1)
    case = b.case(case_id="c1")
    put(b)
    work(b, fail(KeyError()))
    assert row(b)["seen"] == f"act@{case['updated_at']}" and queue.fill(b.store, ("act",)) == 0


def test_an_attempt_that_lost_its_lease_records_nothing():
    b = board()
    put(b)
    item, = take(b)
    b.store.update("work", {}, {"lease_owner": "other"})
    assert queue.fail(b.store, b.cfg, item, "x", 0) == "lost" and queue.postpone(b.store, b.cfg, item, Unavailable("x"), 0) == "lost" and queue.fail(b.store, b.cfg, {**item, "work_id": "gone"}, "x", 0) == "lost" and b.store.count("work_runs") == 0
    b.store.update("work", {}, {"state": "queued", "lease_owner": None})
    assert work(b, fail(LostLease("x")), limit=1) == {"lost_lease": 1} and row(b)["state"] == "leased"


def test_an_outage_costs_no_attempt_and_the_pause_grows():
    b = board()
    put(b)
    for n, wait in enumerate([30, 60, 120, 240, 480, 900, 900], 1):
        assert work(b, fail(Unavailable("x")), limit=1) == {"postponed": 1}
        w = row(b)
        assert (w["state"], w["attempts"], w["result"], w["error"], w["waiting_on"], w["not_before"], w["lease_owner"]) == ("queued", 0, f"postponed {n}", "Unavailable", None, util.iso(util.now() + util.timedelta(seconds=wait)), None)
        b.later(seconds=wait)
    assert work(b, lambda item: ("act", None)) == {"act": 1} and b.alerts() == []
    b.store.update("work", {}, {"state": "queued", "result": "postponed x"})
    work(b, fail(TimeoutError()), limit=1)
    assert row(b)["result"] == "postponed 1"


def test_work_that_may_not_run_waits_by_name_with_all_of_its_kind():
    b = board()
    for i in range(3):
        put(b, f"s{i}", "sentinel_check", created_at=util.ago(hours=i))
    put(b, "c1")
    seen = []

    def handler(item):
        seen.append(item["kind"])
        if item["kind"] == "sentinel_check":
            raise queue.NotNow("reruns")
        return "act", None
    assert work(b, handler) == {"act": 1, "postponed": 1} and seen == ["advance", "sentinel_check"]
    assert {(w["waiting_on"], w["not_before"]) for w in b.store.select("work", {"kind": "sentinel_check"})} == {("reruns", None)} and row(b)["waiting_on"] is None and b.store.select("work_runs", {"result": "postponed"})[0]["error_ref"] is None
    assert queue.release(b.store, "checker") == 0 and queue.release(b.store, "reruns") == 3 and len(queue.ready(b.store, 9)) == 3


def test_what_is_no_longer_out_is_let_go():
    b = board()
    put(b, "c1", waiting_on="models"), put(b, "c2", waiting_on="models"), put(b, "c3", waiting_on="reruns"), put(b, "c4")
    assert queue.release_ready(b.store, b.cfg) == 2 and row(b, "c3")["waiting_on"] == "reruns", "reruns are off"
    assert queue.release_ready(b.store) == 1 and queue.release_ready(b.store) == 0
    put(b, "c5", waiting_on=queue.CHECKER)
    for minutes, out in ((59, True), (2, False)):
        b.later(minutes=minutes)
        assert (queue.CHECKER in queue.out(b.store)) is out
    assert "reruns" in queue.out(b.store, b.cfg) and "reruns" not in queue.out(b.store)


def test_a_worker_stops_at_its_limit_at_its_time_and_at_the_switch(monkeypatch):
    from core import controls
    b = board()
    for i in range(5):
        put(b, f"c{i}")
    assert work(b, lambda item: ("act", None), limit=2) == {"act": 2} and work(b, lambda item: ("act", None), seconds=0) == {}
    controls.set_stop(b.store, True, "ann", "wait for me")
    assert work(b, lambda item: ("act", None)) == {} and b.store.count("work", {"state": "queued"}) == 3
    controls.set_stop(b.store, False, "ann", "go on then")
    assert queue.drain(b.store, b.cfg, b.target, lambda item: ("act", None)) == {"act": 3}


def test_while_the_store_is_away_a_worker_waits_and_then_hands_back(monkeypatch):
    from core.store import StoreUnavailable
    b, pauses, away = board(), [], [True]
    put(b)
    monkeypatch.setattr(queue, "_pause", pauses.append)
    monkeypatch.setattr(queue.random, "random", lambda: 0.0)
    select = b.store.select
    b.store.select = lambda *a, **k: (_ for _ in ()).throw(StoreUnavailable("x")) if away[0] else select(*a, **k)
    assert work(b, lambda item: ("act", None)) == {"store_away": 1} and pauses == [1, 2, 4, 8, 16, 30, 30] and sum(pauses) <= queue.PATIENCE
    pauses.clear()
    assert work(b, lambda item: ("act", None), seconds=10) == {"store_away": 1} and pauses in ([1, 2, 4], [1, 2])
    pauses.clear()
    monkeypatch.setattr(queue, "_pause", lambda s: away.__setitem__(0, False))
    assert work(b, lambda item: ("act", None)) == {"act": 1}


def test_what_the_reaper_set_aside_is_told_by_the_run():
    b = board()
    for kind, n in (("advance", 2), ("sentinel_check", 1)):
        for i in range(n):
            put(b, f"c{i}", kind, state="leased", attempts=4, lease_owner="w", lease_until=util.ago(seconds=1))
    put(b, "old", state="dead")
    put(b, "bad", attempts=3), put(b, "badcheck", "sentinel_check", attempts=3)
    assert queue.drain(b.store, b.cfg, b.target, fail(KeyError())) == {"failed_dead": 2, "checks_set_aside": 2, "set_aside_by_reaper": 3}
    assert queue._set_aside_since(b.store, None, {}) == {} == queue._set_aside_since(b.store, {}, {"store_away": 1}) == queue._set_aside_since(b.store, queue.set_aside(b.store), {})


def test_without_settings_a_worker_does_what_the_shipped_ones_say():
    b, bare = board(), Config({})
    q = b.cfg.data["queue"]
    for cfg in (b.cfg, bare):
        for i, held in enumerate((lambda: queue.claim(b.store, cfg, "w")[0], lambda: queue.claim_one(b.store, cfg, "w", queue.work_id("advance", "c1")))):
            put(b), b.store.update("work", {}, {"state": "queued", "attempts": 0, "not_before": None})
            w = held()
            assert w["lease_until"] == util.iso(util.now() + util.timedelta(seconds=q["lease_seconds"])) and w["attempts"] == 1
            b.later(minutes=3)
            queue.renew(b.store, cfg, w)
            assert row(b)["lease_until"] == util.iso(util.now() + util.timedelta(seconds=q["lease_seconds"]))
        for attempts in range(1, q["max_attempts"] + 1):
            b.store.update("work", {}, {"state": "leased", "attempts": attempts, "lease_owner": "w:1"})
            dead = attempts == q["max_attempts"]
            assert queue.fail(b.store, cfg, row(b), "KeyError", 0.0) == ("dead" if dead else "queued")
            assert row(b)["not_before"] == (None if dead else util.iso(util.now() + util.timedelta(seconds=q["backoff_seconds"] * 2 ** (attempts - 1))))
        b.store.update("work", {}, {"state": "leased", "attempts": 2, "lease_owner": "w:1", "result": None})
        queue.postpone(b.store, cfg, row(b), Unavailable("x"), 0.0)
        assert row(b)["not_before"] == util.iso(util.now() + util.timedelta(seconds=q["backoff_seconds"])) and row(b)["attempts"] == 1


def test_an_attempt_is_written_down_with_how_long_it_took(monkeypatch):
    b, clock = board(), [1000.0]
    monkeypatch.setattr(queue.time, "time", lambda: clock[0])

    def handler(item):
        clock[0] += 2.5
        b.store.count("cases")
        if item["subject"] == "bad":
            raise KeyError("x" * 300)
        if item["subject"] == "away":
            raise Unavailable("x")
        return "act", None
    put(b, "good", priority=9), put(b, "bad", priority=5), put(b, "away")
    assert work(b, handler) == {"act": 1, "failed_queued": 1, "postponed": 1}
    runs = {r["subject"]: r for r in b.store.select("work_runs")}
    assert {s: (r["result"], r["duration_ms"], r["attempt"], r["worker"]) for s, r in runs.items()} == {"good": ("act", 2500, 1, "worker-1"), "bad": ("failed", 2500, 1, "worker-1"), "away": ("postponed", 2500, 1, "worker-1")}
    assert runs["good"]["statements"] >= 1 and runs["bad"]["statements"] == runs["away"]["statements"] == 0 and row(b, "good")["duration_ms"] == row(b, "bad")["duration_ms"] == 2500
    assert runs["bad"]["error_ref"] == row(b, "bad")["error_ref"] and row(b, "bad")["error"] == "KeyError" and b.log("work.retry")[0]["detail"]["retry_in_seconds"] == b.cfg.data["queue"]["backoff_seconds"]


def test_a_result_that_meets_another_writer_is_written_at_the_third_try(monkeypatch):
    b, pauses, left = board(), [], [0]
    monkeypatch.setattr(queue.time, "sleep", pauses.append)
    update = b.store.update

    def busy(table, where, values):
        if values.get("state") == "done" and left[0]:
            left[0] -= 1
            raise WriteConflict("x")
        return update(table, where, values)
    b.store.update = busy
    for conflicts, ok in ((1, True), (2, True), (3, False)):
        put(b), update("work", {}, {"state": "queued", "attempts": 0})
        item, left[0] = take(b)[0], conflicts
        pauses.clear()
        if ok:
            assert queue.complete(b.store, item, "act", None, 0.0, 1) is True and row(b)["state"] == "done" and row(b)["attempts"] == 0
        else:
            with pytest.raises(WriteConflict):
                queue.complete(b.store, item, "act", None, 0.0, 1)
        assert len(pauses) == min(conflicts, 2) and pauses == sorted(pauses) and 0 < sum(pauses) < 2


def test_what_could_not_be_handed_back_is_tried_again_before_anything_new(monkeypatch):
    from core.store import StoreUnavailable
    b, told, broken = board(), [], [1]
    put(b, "first", priority=9), put(b, "second")
    real = queue.postpone

    def once(store, cfg, item, exc, started):
        told.append(item["subject"])
        if broken[0]:
            broken[0] -= 1
            raise StoreUnavailable("x")
        return real(store, cfg, item, exc, started)
    monkeypatch.setattr(queue, "postpone", once)

    def handler(item):
        told.append(f"work {item['subject']}")
        if item["subject"] == "first":
            raise Unavailable("x")
        return "act", None
    assert work(b, handler) == {"postponed": 1, "act": 1}
    assert told == ["work first", "first", "first", "work second"] and row(b, "first")["state"] == "queued" and row(b, "first")["lease_owner"] is None
    # the budget ends first: one last try, and what is left then runs out by itself
    for tries, out in ((1, {"postponed": 1}), (2, {"postponed": 1, "left_leased": 1})):
        b.store.update("work", {"subject": "first"}, {"state": "queued", "not_before": None, "result": None, "attempts": 0})
        broken[0] = tries
        assert work(b, handler, limit=1) == out and row(b, "first")["state"] == ("queued" if tries == 1 else "leased")


def test_a_failure_that_cannot_be_written_down_is_counted_and_the_line_goes_on(monkeypatch):
    b = board()
    put(b, "bad", priority=9), put(b, "good")
    handler = lambda item: fail(KeyError())(item) if item["subject"] == "bad" else ("act", None)  # noqa: E731
    with monkeypatch.context() as m:
        m.setattr(queue, "fail", lambda *a, **k: (_ for _ in ()).throw(ValueError("x")))
        assert work(b, handler) == {"failed_unrecorded": 1, "act": 1} and row(b, "bad")["state"] == "leased"
    b.store.update("work", {"subject": "bad"}, {"state": "queued", "attempts": 0})
    with monkeypatch.context() as m:
        m.setattr(queue, "fail", lambda *a, **k: (_ for _ in ()).throw(Unavailable("x")))
        assert work(b, handler) == {"failed_unrecorded": 1} and row(b, "bad")["state"] == "queued", "handed back at the end, because the store answers again"


def test_a_result_that_came_after_the_lease_is_counted_as_lost():
    b = board()
    put(b, "a", priority=5), put(b, "b")

    def handler(item):
        if item["subject"] == "b":
            raise LostLease("b")
        b.store.update("work", {"subject": "a"}, {"lease_owner": "other"})
        return "act", None
    assert work(b, handler) == {"lost_lease": 2} and not b.store.count("work_runs")


def test_several_workers_share_the_limit_and_their_sums_are_added(monkeypatch):
    b, seen = board(), []
    monkeypatch.setattr(queue, "work", lambda store, cfg, platform, handler, worker="worker-1", limit=200, seconds=None: seen.append((worker, limit, seconds)) or {"act": 2, worker: 1})
    assert queue.drain(b.store, b.cfg, None, None, workers=3, limit=10, seconds=7) == {"act": 6, "worker-1": 1, "worker-2": 1, "worker-3": 1}
    assert sorted(seen) == [("worker-1", 3, 7), ("worker-2", 3, 7), ("worker-3", 3, 7)]
    seen.clear()
    assert queue.drain(b.store, b.cfg, None, None, workers=5, limit=2)["act"] == 10 and {n for _, n, _ in seen} == {1}
    seen.clear()
    assert queue.drain(b.store, b.cfg, None, None, workers=1, limit=9)["act"] == 2 and seen == [("worker-1", 9, None)]


def test_a_long_error_is_cut_and_a_row_without_a_count_is_at_its_first_try():
    b = board()
    put(b), b.store.update("work", {}, {"state": "leased", "attempts": None, "lease_owner": "w:1"})
    assert queue.fail(b.store, b.cfg, row(b), "E" * 500, 0.0) == "queued" and set(row(b)["error"]) == {"E"} and 20 <= len(row(b)["error"]) <= 200
    assert row(b)["not_before"] == util.iso(util.now() + util.timedelta(seconds=b.cfg.data["queue"]["backoff_seconds"])) and b.store.select("work_runs")[0]["attempt"] == 1
    assert str(queue.NotNow("reruns")).endswith("reruns") and queue.NotNow("reruns").dependency == "reruns"


# ---- cases ---------------------------------------------------------------------------------------------------------------
def turn(b, tid, key="revenue", question="What was net revenue?", **kw):
    row = {"turn_id": tid, "pattern_key": key, "question": question, "time": util.iso(), "cited_assets": ["main.sales.orders"], **kw}
    b.store.insert("turns_redacted", {**{c: None for c in TABLES["turns_redacted"]["columns"]}, **{k: v for k, v in row.items() if k in TABLES["turns_redacted"]["columns"]}})
    return row


def test_a_complaint_opens_joins_or_reopens():
    b = board()
    first = turn(b, "t1")
    cid, how = cases.open_case(b.store, first, "thumb_down", {"impact_tier": 2})
    c = b.store.get("cases", cid)
    assert how == "opened" and (c["state"], c["turn_ids"], c["domain"], c["assets"], c["impact"], c["priority"], c["reopened"], c["reach"], c["planted"], c["search"], c["related_cases"]) == ("open", ["t1"], "sales", ["main.sales.orders"], 2, 3.0, 0, 0, False, "what was net revenue?", [])
    assert cases.open_case(b.store, first, "x") == (cid, "exists") and b.log("case.opened")[0]["detail"] == {"turn_id": "t1", "trigger": "thumb_down", "planted": False}
    b.later()
    assert cases.open_case(b.store, turn(b, "t2"), "rephrase") == (cid, "joined") and b.store.get("cases", cid)["turn_ids"] == ["t1", "t2"] and b.store.get("cases", cid)["updated_at"] == util.iso() and b.log("case.joined")[0]["detail"] == {"turn_id": "t2", "trigger": "rephrase"}
    assert cases.open_case(b.store, turn(b, "t3", key="orders"), "x")[1] == "opened" and cases.open_case(b.store, turn(b, "t4", key=""), "x")[1] == "opened"


@pytest.mark.parametrize("state, sent, how", [("learn", "before", "reopened"), ("close", "before", "reopened"), ("learn", "same", "opened"), ("learn", "after", "opened"), ("learn", None, "opened"), ("review", "before", "joined")])
def test_a_closed_case_opens_again_only_after_its_fix(state, sent, how):
    b = board()
    c = b.case(state, reopened=1, closed_at=util.iso())
    if sent:
        b.fix(c, state="confirmed", handed_off_at={"before": util.ago(hours=1), "same": util.iso(), "after": util.iso(util.now() + util.timedelta(hours=1))}[sent])
    b.fix(c, state="approved", handed_off_at=util.ago(hours=2)), b.fix(c, state="watching")
    cid, got = cases.open_case(b.store, turn(b, "t9"), "thumb_down")
    now = b.store.get("cases", c["case_id"])
    assert got == how and (cid == c["case_id"]) is (how != "opened")
    if how == "reopened":
        assert (now["state"], now["reopened"], now["reopened_by_fix"], now["closed_at"], now["turn_id"], now["turn_ids"][-1]) == ("investigate", 2, None, None, "t9", "t9") and now["reopened_at"] == now["updated_at"] > c["updated_at"] and now["note"].startswith("reopened: ")
    if how == "opened":
        assert b.store.get("cases", cid)["related_cases"] == [c["case_id"]] and now["state"] == state


def test_a_planted_case_stands_alone():
    b = board()
    cid, _ = cases.open_case(b.store, turn(b, "t1"), "x", planted=True, expected="ai_wrong")
    c = b.store.get("cases", cid)
    assert c["planted"] and c["expected_verdict"] == "ai_wrong" and c["related_cases"] == []
    assert cases.open_case(b.store, turn(b, "t2"), "x")[1] == "opened" and cases.open_case(b.store, turn(b, "t3"), "x", planted=True)[1] == "opened", "nobody joins one, and one joins nobody"


def test_where_a_question_belongs():
    assert [cases.domain_of(a) for a in (["main.sales.orders"], ["agent:finance.x", "gold.revenue"], ["orders"], [], None)] == ["sales", "gold", "unknown", "unknown", "unknown"]
    assert cases.priority("data_wrong", 0, 0) == 1.3 and cases.priority("ai_wrong", 5, 1, 3) == round(1.2 * 2 * 2 * 1.2, 2) and cases.priority("org_disagrees", 20, 0) == cases.priority("org_disagrees", 21, 0) == 5.5 and cases.priority(None, 0, 2, 11) == cases.priority("unresolved", 0, 2, 99) == 6.0 and cases.priority("belief_wrong", 0, 0) == 0.8


def test_moving_a_case():
    b = board()
    c = b.case("act")
    cid = c["case_id"]
    b.add("clusters", case_id=cid, open=True)
    b.later()
    assert cases.set_state(b.store, cid, "close", "ann", was="act", note="n") is True and cases.last_written(cid) == f"close@{util.iso()}"
    now = b.store.get("cases", cid)
    assert (now["state"], now["note"], now["closed_at"], now["updated_at"]) == ("close", "n", util.iso(), util.iso()) and b.store.select("clusters")[0]["open"] is False and b.log("case.state")[0]["detail"] == {"state": "close"}
    cases.clear_written(cid)
    assert cases.last_written(cid) is None and cases.set_state(b.store, cid, "act", "ann", was="act") is False and cases.last_written(cid) is None and len(b.log("case.state")) == 1, "somebody has moved it"
    assert cases.set_state(b.store, cid, "review", "ann") is True and b.store.select("clusters")[0]["open"] is True
    b.store.update("clusters", {}, {"open": False})
    assert cases.set_state(b.store, cid, "act", "ann") and b.store.select("clusters")[0]["open"] is False, "a case that was not closed leaves it alone"
    assert cases.set_state(b.store, cid, "close", "ann", closed_at="2026-01-01T00:00:00.000Z") and b.store.get("cases", cid)["closed_at"] == "2026-01-01T00:00:00.000Z"


def test_two_changes_at_one_moment_are_two_versions():
    b = board()
    c = b.case("learn")
    assert cases._later(util.iso()) == util.iso(util.now() + util.timedelta(milliseconds=1)) and cases._later(None) == util.iso()
    cases.reopen(b.store, c, "it came back", "ann", {"k": 1}, by_fix="f1")
    now = b.store.get("cases", c["case_id"])
    assert now["updated_at"] != c["updated_at"] and now["reopened_by_fix"] == "f1" and now["turn_ids"] == c["turn_ids"] and b.log("case.reopened")[0]["detail"] == {"k": 1}


# ---- what each identity may do --------------------------------------------------------------------------------------------
def test_each_identity_gets_what_it_needs_and_no_more():
    b = board()
    cfg = Config({**b.cfg.data, "catalog": "cat", "schemas": {"restricted": "r", "analytics": "a"}, "sources": {"traces": {"location": "x.y.traces"}, "audit": {"location": " "}},
                  "identities": {"intake": "in", "app": "app", "verifier": "ver", "seal": "seal", "erasure": "era", "test": [{"name": "t1", "lacks": ["a.b.c", "d"]}]}, "roles": {"reviewers": ["rev"]}})
    sql = [s for s in grants.statements(cfg) if not s.startswith("--")]
    of = lambda who: [s.split(" TO ")[0] for s in sql if s.endswith(f"TO `{who}`")]  # noqa: E731
    writes = lambda who: {s.split("`")[-2] for s in of(who) if "MODIFY" in s}  # noqa: E731
    assert of("in")[-3:] == ["GRANT SELECT, MODIFY, CREATE TABLE ON SCHEMA `cat`.`r`", "GRANT SELECT, MODIFY, CREATE TABLE ON SCHEMA `cat`.`a`", "GRANT SELECT ON TABLE x.y.traces"] and "GRANT USE CATALOG, CREATE SCHEMA ON CATALOG `cat`" in of("in")
    assert writes("app") == {"a", *grants.APP_RESTRICTED} and not any("`turns`" in s for s in of("app")) and of("ver") == []
    assert {"seals", "alerts"} <= writes("seal") and not writes("seal") & {"approvals", "activity_log", "cases", "fixes"} and [s for s in of("seal") if "activity_log" in s] == ["GRANT SELECT ON TABLE `cat`.`r`.`activity_log`"] and "GRANT SELECT ON TABLE `cat`.`a`.`approvals`" in of("seal")
    assert {"turns", "cases", "activity_log", "settings"} <= writes("era") and "approvals" not in writes("era") and "GRANT SELECT, MODIFY ON TABLE `cat`.`r`.`turns`" in of("era") and "GRANT SELECT, MODIFY ON TABLE `cat`.`a`.`cases`" in of("era")
    assert of("rev") == ["GRANT USE CATALOG ON CATALOG `cat`", "GRANT USE SCHEMA ON SCHEMA `cat`.`r`", "GRANT SELECT ON SCHEMA `cat`.`r`"]
    text = "\n".join(grants.statements(cfg))
    needs = next(s for s in grants.statements(cfg) if "CAN USE on the SQL warehouse" in s)      # no SQL grants it, so it is said, and for everybody who runs a statement
    assert needs.endswith(": in, app, ver, seal, era, rev.")
    assert "t1: read-only test identity that must NOT hold access to a.b.c, d" in text and all(f"`{t}`" in text.split(" are created with delta.appendOnly = true")[0].split("\n")[-1] for t in ("activity_log", "approvals", "guard_events", "seals")) and "No MODIFY anywhere" in text
    bare = grants.statements(Config({**b.cfg.data, "sources": {}, "identities": {}, "roles": {}}))
    assert "TO `arbiter-intake`" in bare[1] and len(bare) == 7
