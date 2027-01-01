"""Benchmark checks as ordinary work: the queue's workers run them, hold them back while reruns may not run, set aside the
ones that keep failing in their own words, and never mistake one for a case."""
from datetime import timedelta

import pytest

from agents.sentinel import agent as sentinel
from core import approvals, benchmark, breaker, health, incidents, pipeline, queue, reconcile, util
from core.config import effective
from core.log import set_setting
from core.platform import Verified
from jobs import run as jobs
from tests.adapter.test_sentinel import TABLE, make  # noqa: F401  (a platform of plain numbers and its benchmark)


@pytest.fixture(autouse=True)
def clock():
    yield
    util.set_now(None)
    breaker.forget()


def owed(store):
    return {w["state"]: store.count("work", {"kind": sentinel.KIND, "state": w["state"]}) for w in store.select("work", {"kind": sentinel.KIND}, columns=["state"])}


def test_the_job_owes_and_the_workers_check(make, store, cfg):  # noqa: F811
    p = make(6)
    p.change("instruction_change")
    p.says["What was metric3 last year?"] = 1.0
    out = sentinel.run(store, cfg, p)
    assert (out["checked"], out["pending"]) == (0, 6) and not p.log, "the hourly job only writes them down"
    ran = pipeline.run(store, cfg, p)
    assert (ran["holds"], ran["broke"]) == (5, 1) and sorted(p.checked())[:6] == sorted(p.true) and owed(store) == {"done": 6}
    (case,) = store.select("cases")
    assert case["trigger"] == "sentinel"
    pipeline.run(store, cfg, p)             # the case it opened is worked like any other, and no check is run twice
    assert store.count("activity_log", {"action": "sentinel.check"}) == 6


def test_checks_wait_together_while_reruns_are_off(make, store, cfg):  # noqa: F811
    """Reruns ship off, so this is the normal state: nothing may be tried again and again, and no attempt is used."""
    p = make(40, reruns=False)
    p.change()
    sentinel.run(store, cfg, p)
    assert pipeline.run(store, cfg, p).get("postponed") == 1, "one is enough to learn it"
    rows = store.select("work", {"kind": sentinel.KIND})
    assert {(w["state"], w["waiting_on"], w["attempts"]) for w in rows} == {("queued", "reruns", 0)}
    for _ in range(3):
        assert "postponed" not in pipeline.run(store, cfg, p)
        assert not reconcile.run(store, cfg, p)["repaired"]
    snap = health.snapshot(store, effective(cfg, store))
    assert snap["checks"]["owed"] == 40 and snap["checks"]["waiting_on"] == "flag_off" and not snap["queue"]["waiting_on_a_dependency"]
    util.set_now(util.now() + timedelta(days=3))
    assert not [t for t in health.snapshot(store, effective(cfg, store))["targets"] if t["ok"] is False and "check" in t["name"]], "waiting for a switch is not a missed target"
    set_setting(store, "features", {"reruns": True}, "test")
    assert [t["actual"] for t in health.snapshot(store, effective(cfg, store))["targets"] if t["name"].startswith("Longest a check")] == [72.0]
    assert pipeline.run(store, cfg, p)["holds"] == 40 and owed(store) == {"done": 40}


def test_no_checker_holds_checks_back_and_not_cases(make, store, cfg):  # noqa: F811
    p = make(3)
    p.true = dict.fromkeys(p.true, Verified(None, "sim", "not_cleared"))
    p.change()
    sentinel.run(store, cfg, p)
    assert pipeline.run(store, cfg, p)["postponed"] == 1
    assert {w["waiting_on"] for w in store.select("work")} == {queue.CHECKER} and not breaker.status(store)


def owes(p, store, cfg):
    p.change()
    sentinel.run(store, cfg, p)


def case(store, n, **more):
    store.insert("cases", {"case_id": f"case_{n}", "state": "open", "priority": 1.0, "turn_id": f"t{n}", "turn_ids": [f"t{n}"], "opened_at": util.iso(), "updated_at": util.iso(), "planted": False, **more})


@pytest.mark.parametrize("worker", ["worker-1", "worker-2", "worker-3", "worker-4", "inline"])
def test_no_check_is_taken_while_a_case_is_due(make, store, cfg, worker):  # noqa: F811
    """Popular questions weigh more than most cases, and these have waited for a week longer."""
    p = make(30)
    for b in store.select("benchmark"):
        store.insert("turns", [{"turn_id": f"{b['benchmark_id']}_{i}", "time": util.iso(), "pattern_key": b["pattern_key"], "question": "q"} for i in range(20)])
    owes(p, store, cfg)
    assert min(w["priority"] for w in store.select("work")) >= 5
    util.set_now(util.now() + timedelta(days=7))
    for i in range(20):
        case(store, i, priority=0.5 + i / 10)
    queue.fill(store, pipeline.STEPS)
    assert queue.ready(store, 12)[0]["subject"] == "case_19", "and the most important case is among the few rows that are read"
    taken = []
    while got := queue.claim(store, cfg, worker, 1):
        taken += [w["kind"] for w in got]
    assert taken == ["advance"] * 20 + [sentinel.KIND] * 30 and list(queue.HANDLES) == sorted(queue.HANDLES), "the database sorts by the word"


def test_the_test_after_an_outage_is_a_case_when_one_waits(store, cfg, monkeypatch):
    for kind, subject, priority in ((sentinel.KIND, "bm@t", 9.0), ("advance", "case_1", 1.0)):
        store.insert("work", {**queue._row(kind, subject, priority), "waiting_on": "genie_one"})
    monkeypatch.setattr(breaker, "status", lambda store: {"genie_one": {"due": True}})
    assert [w["subject"] for w in queue.ready(store, 5)] == ["case_1"]


@pytest.mark.parametrize("why", ["switched_off", "may_not_run"])
def test_without_a_checker_the_checks_wait_and_health_says_how_long(make, store, cfg, monkeypatch, why):  # noqa: F811
    """Three days, a worker every ten minutes and the reconciler every hour. Nothing is tried at every run, nothing is called
    a repair, and the time does not start again at each try."""
    p, now = make(5), util.now()
    monkeypatch.setattr(benchmark, "can_check", lambda cfg: why != "switched_off")
    right, p.true = p.true, dict.fromkeys(p.true, Verified(None, "sim", "not_cleared"))
    owes(p, store, cfg)
    for i in range(1, 6 * 72 + 1):
        util.set_now(now + timedelta(minutes=10 * i))
        pipeline.run(store, cfg, p)
        if i % 6 == 0:
            assert not reconcile.run(store, cfg, p)["repaired"], i
    snap = health.snapshot(store, effective(cfg, store))
    assert (snap["checks"]["owed"], snap["checks"]["waiting_on"]) == (5, health.NO_CHECKER) and snap["checks"]["oldest_hours"] == pytest.approx(72, abs=0.2)
    (target,) = [t for t in snap["targets"] if t["name"] == "Longest a check of a benchmark question has waited"]
    assert target["ok"] is False and target["actual"] > 71
    assert store.count("work_runs") == (1 if why == "switched_off" else pytest.approx(72, abs=2)), "asked once an hour whether it may run now, and never while none is switched on"
    p.true = right
    monkeypatch.setattr(benchmark, "can_check", lambda cfg: True)
    util.set_now(now + timedelta(hours=74))
    assert pipeline.run(store, cfg, p)["holds"] == 5
    owes(p, store, cfg)
    assert health.snapshot(store, effective(cfg, store))["checks"]["oldest_hours"] < 1, "owed again since the last change, not since the first"


def test_a_case_does_not_wait_for_a_checker_that_is_only_switched_off(store, cfg, monkeypatch):
    """It waited for one that did not answer. That one answers again."""
    monkeypatch.setattr(benchmark, "can_check", lambda cfg: False)
    case(store, 1)
    queue.fill(store, pipeline.STEPS)
    store.update("work", {}, {"waiting_on": "verifier"})
    assert queue.release_ready(store, cfg) == 1


@pytest.mark.parametrize("cases, checks, died, words", [(0, 1, False, "a check of a benchmark question was"), (1, 0, False, "a case was"), (1, 2, False, "a case and a check of a benchmark question were"),
                                                        (0, 2, True, "a check of a benchmark question was"), (2, 0, True, "a case was"), (1, 1, True, "a case and a check of a benchmark question were")])
def test_what_was_set_aside_is_called_what_it_is(make, store, cfg, cases, checks, died, words):  # noqa: F811
    make(1)
    for kind, n in (("advance", cases), (sentinel.KIND, checks)):
        for i in range(n):
            if kind == "advance":
                case(store, i)
            store.insert("work", {**queue._row(kind, f"case_{i}" if kind == "advance" else f"bm{i}@{TABLE}", 1.0), "attempts": 4 if died else 3,
                                  **({"state": "leased", "lease_owner": "gone", "lease_until": util.ago(hours=1)} if died else {})})

    def broken(item):
        raise KeyError("x")
    out = queue.drain(store, cfg, None, broken)
    assert jobs.failed("worker", out) == f"{words} set aside after every retry failed", out
    snap = health.snapshot(store, effective(cfg, store))
    missed = {t["name"]: t["actual"] for t in snap["targets"] if t["ok"] is False and "set aside" in t["name"]}
    assert missed == {k: n for k, n in (("Cases set aside after every retry failed", cases), ("Checks of benchmark questions set aside after every retry failed", checks)) if n}
    assert snap["queue"]["set_aside"] == cases + checks and snap["checks"]["set_aside"] == checks
    health.check(store, effective(cfg, store))
    assert {i["kind"] for i in incidents.derive(store, cfg)} >= {"set_aside"} and not [i for i in incidents.derive(store, cfg) if i["kind"] == "service_target" and "set aside" in i["title"]], "one problem, one incident"


def test_an_outage_uses_no_attempt(make, store, cfg):  # noqa: F811
    p = make(3)
    p.down = {"verify"}
    p.change()
    sentinel.run(store, cfg, p)
    assert pipeline.run(store, cfg, p)["postponed"] == 3
    assert {w["attempts"] for w in store.select("work")} == {0} and not store.count("alerts", {"kind": "work_dead"})


def test_a_check_that_keeps_failing_is_set_aside_in_its_own_words(make, store, cfg):  # noqa: F811
    """Later each time (one, two and four hours), then a person is told, and nobody is told that a case failed."""
    p, now, bad, tried = make(2), util.now(), "What was metric0 last year?", []
    p.true[bad] = Verified(None, "sim", "route_failed", 0.1)
    p.change()
    sentinel.run(store, cfg, p)
    for hour in range(12):
        util.set_now(now + timedelta(hours=hour, minutes=hour))
        before = p.checked().count(bad)
        pipeline.run(store, cfg, p)
        tried += [hour] * (p.checked().count(bad) - before)
    assert tried == [0, 1, 3, 7]
    (alert,) = store.select("alerts", {"kind": "work_dead"})
    assert alert["message"].startswith("A check of a benchmark question failed 4 times") and "case" not in alert["message"].lower()
    (found,) = [i for i in incidents.derive(store, cfg) if i["kind"] == "set_aside"]
    assert found["title"].startswith("1 check set aside") and not found["affected"]["cases"]
    (row,) = health.snapshot(store, effective(cfg, store))["set_aside"]
    assert (row["kind"], row["case_id"]) == (sentinel.KIND, "") and TABLE in row["label"]
    p.true[bad] = 100.0
    queue.retry(store, row["work_id"], "admin@example.invalid")
    assert pipeline.run(store, cfg, p)["holds"] == 1


def test_a_check_whose_worker_died_is_taken_back_and_set_aside_in_its_own_words(make, store, cfg):  # noqa: F811
    p, now = make(1), util.now()
    p.change()
    sentinel.run(store, cfg, p)
    for n in range(4):
        util.set_now(now + timedelta(hours=20 * n))
        assert queue.claim(store, cfg, "w")
        util.set_now(now + timedelta(hours=20 * n + 1))
        assert queue.reap(store, cfg) == 1
    (alert,) = store.select("alerts", {"kind": "work_dead"})
    assert alert["message"].startswith("A check of a benchmark question failed 4 times")


def test_a_case_set_aside_keeps_the_words_for_a_case(store, cfg):
    store.insert("cases", {"case_id": "case_x", "state": "open", "turn_ids": [], "opened_at": util.iso(), "updated_at": util.iso()})
    queue.enqueue(store, "advance", "case_x")
    for _ in range(4):
        store.update("work", {}, {"not_before": None})
        (item,) = queue.claim(store, cfg, "w")
        queue.fail(store, cfg, item, "ValueError", 0.0)
    assert approvals.alerts(store)[0]["message"].startswith("A case failed 4 times")


def test_a_case_that_waits_for_a_service_says_which(store, cfg):
    store.insert("cases", {"case_id": "case_1", "state": "investigate", "opened_at": util.iso()})
    queue.enqueue(store, "advance", "case_1")
    store.update("work", {}, {"waiting_on": "genie_one", "not_before": util.iso(util.now() + timedelta(minutes=5))})
    snap = health.snapshot(store, effective(cfg, store))
    assert [(w["case_id"], w["on"], bool(w["since"])) for w in snap["waiting_for"]] == [("case_1", "genie_one", True)] and snap["waiting_for"][0]["label"] == breaker.DEPENDENCIES["genie_one"]
