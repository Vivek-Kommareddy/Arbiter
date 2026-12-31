"""Benchmark checks as ordinary work: the queue's workers run them, hold them back while reruns may not run, set aside the
ones that keep failing in their own words, and never mistake one for a case."""
from datetime import timedelta

import pytest

from agents.sentinel import agent as sentinel
from core import approvals, breaker, health, incidents, pipeline, queue, reconcile, util
from core.config import effective
from core.log import set_setting
from core.platform import Verified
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
    assert [t["actual"] for t in health.snapshot(store, effective(cfg, store))["targets"] if "benchmark question" in t["name"]] == [72.0]
    assert pipeline.run(store, cfg, p)["holds"] == 40 and owed(store) == {"done": 40}


def test_no_checker_holds_checks_back_and_not_cases(make, store, cfg):  # noqa: F811
    p = make(3)
    p.true = dict.fromkeys(p.true, Verified(None, "sim", "not_cleared"))
    p.change()
    sentinel.run(store, cfg, p)
    assert pipeline.run(store, cfg, p)["postponed"] == 1
    assert {w["waiting_on"] for w in store.select("work")} == {"verifier"} and not breaker.status(store)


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
