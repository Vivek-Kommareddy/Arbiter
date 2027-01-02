"""Running at volume: the work queue, grouping, late rows, health, the evaluation gate and the load test.

Invented data only.
"""
from core import approvals
import os
import threading
from datetime import timedelta

import pytest

from conftest import World
from core import evals, health, learning, pipeline, queue, util
from core.log import set_setting, setting
from intake import cluster


@pytest.fixture()
def world():
    return World(reruns=True)


# ---- the work queue -----------------------------------------------------------------------------

def test_a_case_is_queued_once_however_often_it_is_asked(world):
    first = queue.fill(world.store, pipeline.STEPS)
    assert first == world.store.count("cases", {"state": ("in", list(pipeline.STEPS))}) > 0
    assert queue.fill(world.store, pipeline.STEPS) == 0
    assert queue.enqueue(world.store, "advance", world.store.select("cases", limit=1)[0]["case_id"]) is None


def test_two_workers_never_hold_the_same_case(world):
    queue.fill(world.store, pipeline.STEPS)
    got: dict[str, list] = {"a": [], "b": []}
    go = threading.Barrier(2)

    def take(name):
        go.wait()
        while True:
            items = queue.claim(world.store, world.cfg, name, 3)
            if not items:
                return
            got[name] += [i["subject"] for i in items]
    threads = [threading.Thread(target=take, args=(n,)) for n in got]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not set(got["a"]) & set(got["b"])
    assert len(got["a"]) + len(got["b"]) == world.store.count("work") == len(set(got["a"] + got["b"]))


def test_a_failing_case_is_retried_with_a_growing_wait_then_set_aside(world):
    case = world.store.select("cases", limit=1)[0]["case_id"]
    queue.enqueue(world.store, "advance", case)

    def broken(item):
        raise RuntimeError("warehouse timed out")
    waits = []
    for attempt in range(1, 5):
        assert queue.work(world.store, world.cfg, None, broken) == {"failed_dead" if attempt == 4 else "failed_queued": 1}
        w = world.store.select("work", {"subject": case})[0]
        if attempt < 4:
            assert w["state"] == "queued" and w["attempts"] == attempt
            assert queue.claim(world.store, world.cfg, "w", 1) == []              # not before its wait is over
            waits.append(util.parse_ts(w["not_before"]) - util.now())
            world.store.update("work", {"work_id": w["work_id"]}, {"not_before": util.ago(minutes=1)})
    assert waits[0] < waits[1] < waits[2]
    assert w["state"] == "dead" and w["error"] == "RuntimeError"        # the kind of error only: its text can quote a question
    assert any(a["kind"] == "work_dead" for a in approvals.alerts(world.store))
    assert queue.fill(world.store, pipeline.STEPS) >= 0 and world.store.count("work", {"subject": case, "state": "queued"}) == 0   # not re-queued behind a person's back
    queue.retry(world.store, w["work_id"], "admin@example.invalid")
    assert world.store.get("work", w["work_id"])["state"] == "queued"


def test_a_worker_that_dies_gives_its_case_back(world):
    queue.fill(world.store, pipeline.STEPS)
    item = queue.claim(world.store, world.cfg, "doomed", 1)[0]
    assert queue.reap(world.store, world.cfg) == 0
    world.store.update("work", {"work_id": item["work_id"]}, {"lease_until": util.ago(minutes=1)})
    assert queue.reap(world.store, world.cfg) == 1
    again = world.store.get("work", item["work_id"])
    assert again["state"] == "queued" and again["lease_owner"] is None
    # the dead worker's late result is ignored: it no longer holds the lease
    assert queue.complete(world.store, item, "verdict", "x", 0, 1) is False
    assert world.store.get("work", item["work_id"])["state"] == "queued"
    with pytest.raises(queue.LostLease):
        queue.renew(world.store, world.cfg, item)


def test_parallel_workers_reach_the_same_verdicts_as_one():
    one, four = World(reruns=True), World(reruns=True)
    one.investigate()
    from core import benchmark
    benchmark.harvest(four.store, four.cfg, four.platform)
    done = pipeline.run(four.store, four.base, four.platform, workers=4)
    # every case was worked; a case that parked itself is looked at once more, in case something changed meanwhile
    assert four.store.count("work", {"state": "done"}) == four.store.count("cases") and sum(done.values()) >= four.store.count("cases")
    assert not any(k.startswith("failed") for k in done)
    key = lambda w: {c["turn_id"]: (v["verdict"], v["sub_cause"]) for c, e, v in w.labelled()}  # noqa: E731
    a, b = key(one), key(four)
    # The simulator varies about 8% of rerun answers by call order, as Genie itself varies, so one case may differ.
    assert a.keys() == b.keys() and sum(a[k] != b[k] for k in a) <= 1
    right = sum(v["verdict"] == e["verdict"] for c, e, v in four.labelled())
    assert right / len(b) >= 0.95
    assert four.store.count("work", {"state": "dead"}) == 0
    for c in four.store.select("cases"):                 # every case worked exactly once: one live verdict, one thread
        live = [v for v in four.store.select("verdicts", {"case_id": c["case_id"]}) if not v["superseded"]]
        assert len(live) <= 1
        seqs = [m["seq"] for m in four.store.select("messages", {"case_id": c["case_id"]})]
        assert len(seqs) == len(set(seqs))


def test_a_case_waiting_for_a_person_is_not_polled(world):
    world.investigate()
    before = world.store.count("work")
    assert pipeline.run(world.store, world.base, world.platform) == {}
    assert world.store.count("work") == before


def test_an_investigation_writes_its_thread_in_one_statement(world):
    case = world.case_for("D1")
    seen = []
    raw = world.store._run
    world.store._run = lambda sql, params: (seen.append(sql), raw(sql, params))[1]
    pipeline.advance(world.store, world.base, world.platform, case["case_id"])
    world.store._run = raw
    assert sum(1 for s in seen if s.startswith("INSERT INTO messages")) == 2, "one for the investigation, and one for the map after the verdict"
    assert sum(1 for s in seen if s.startswith("INSERT INTO beliefs")) == 1
    assert world.store.count("messages", {"case_id": case["case_id"]}) > 10
    assert len(seen) < 330, len(seen)        # was about 560 before batching and the settings cache


# ---- grouping ------------------------------------------------------------------------------------

def test_time_windows_and_numbers_never_merge():
    assert cluster.slots("What was net revenue last quarter?") != cluster.slots("What was net revenue last month?")
    assert cluster.slots("Top 10 providers this year") != cluster.slots("Top 20 providers this year")
    assert cluster.slots("net revenue last quarter") == cluster.slots("Last quarter: what was net revenue?")


def test_a_reworded_complaint_joins_its_case_but_a_different_measure_does_not(world):
    case = world.case_for("D1")                       # "What was net revenue last quarter?"
    base = world.store.get("turns", case["turn_id"])
    from board.cases import open_case

    def complain(n, question):
        turn = {**base, "turn_id": f"t-new-{n}", "question": question, "pattern_key": util.pattern_key(question)}
        world.store.insert("turns", turn)
        return open_case(world.store, turn, "thumbs_down", cfg=world.cfg)
    # In production the filler words of a workspace are learned from its traffic. Teach a little of it here.
    cluster.learn_words(world.store, [("kindly share figure for", d) for d in ("finance", "claims", "members", "pharmacy", "clinical", "marketing")] * 6)
    q = base["question"].rstrip("?")
    assert "net revenue" in q and "last quarter" in q
    assert complain(1, f"Kindly share the figure: {q}") == (case["case_id"], "joined")
    assert complain(2, f"Kindly share the figure: {q.replace('net revenue', 'gross revenue')}")[0] != case["case_id"]
    assert complain(3, f"Kindly share the figure: {q.replace('last quarter', 'last month')}")[0] != case["case_id"]
    joined = [a for a in world.store.select("activity_log", {"action": "case.joined", "subject": case["case_id"]}) if a["detail"].get("by") == "similarity"]
    assert joined and joined[0]["detail"]["similarity"] >= world.cfg.threshold("cluster_similarity")


def test_grouping_never_merged_two_different_problems(world):
    expected = world.data["expected"]
    for a in world.store.select("activity_log", {"action": "case.joined"}):
        first = world.store.get("cases", a["subject"])["turn_id"]
        e0, e1 = expected.get(first), expected.get(a["detail"]["turn_id"])
        if e0 and e1:
            assert (e0["verdict"], e0["sub_cause"]) == (e1["verdict"], e1["sub_cause"]), (first, a["detail"])


def test_grouping_keeps_no_person_and_can_be_switched_off(world):
    for c in world.store.select("clusters"):
        assert "@" not in " ".join(c["tokens"]) and "example.invalid" not in str(c)
    off = World()
    set_setting(off.store, "features", {"clustering": False}, "test")
    assert off.cfg.flag("clustering") is False


# ---- late rows -----------------------------------------------------------------------------------

def test_a_row_that_lands_late_is_still_taken_and_nothing_is_taken_twice(world):
    from fixtures.generate import SOURCES, stream
    from intake import pipeline as intake
    mark = setting(world.store, "intake.watermark.traces")
    late = stream(6, util.parse_ts(mark) - timedelta(minutes=12), util.parse_ts(mark) - timedelta(minutes=2), 3, tag="late")
    world.store.append_source(SOURCES["traces"], late["traces"])
    turns = world.store.count("turns")
    stats = intake.run(world.store, world.base)
    assert stats["turns"] == len(late["traces"]) and world.store.count("turns") == turns + len(late["traces"])
    cases = world.store.count("cases")
    again = intake.run(world.store, world.base)
    assert again["turns"] == 0 and again["cases_opened"] == 0 and world.store.count("cases") == cases
    assert setting(world.store, "intake.watermark.traces") >= mark             # the checkpoint never moves back


# ---- health and service targets ------------------------------------------------------------------

def test_health_reports_the_queue_and_checks_the_targets(world):
    world.investigate()
    snap = health.snapshot(world.store, world.cfg)
    assert snap["queue"]["done"] == world.store.count("cases") and snap["queue"]["set_aside"] == 0
    assert snap["cost"]["statements_p50"] and snap["latency"]["time_to_verdict_p95_minutes"] is not None
    assert snap["intake"]["grouping_ratio"] > 1
    by = {t["name"]: t for t in snap["targets"]}
    assert by["Cases set aside after every retry failed"]["ok"] is True
    w = world.store.select("work", limit=1)[0]
    world.store.update("work", {"work_id": w["work_id"]}, {"state": "dead", "error": "boom"})
    out = health.check(world.store, world.cfg)
    assert "Cases set aside after every retry failed" in out["breached"]
    alerts = [a for a in approvals.alerts(world.store) if a["kind"] == "service_target"]
    health.check(world.store, world.cfg)
    assert len([a for a in approvals.alerts(world.store) if a["kind"] == "service_target"]) == len(alerts)   # once a day, not every run


# ---- the evaluation gate -------------------------------------------------------------------------

def test_the_labelled_set_only_grows_and_the_first_run_is_the_baseline(world):
    world.investigate()
    first = evals.freeze(world.store, world.cfg)
    assert first["added"] == first["size"] >= 30
    assert evals.freeze(world.store, world.cfg)["added"] == 0
    run = evals.run(world.store, world.cfg, "baseline")
    m = run["metrics"]
    assert run["passed"] and m["accuracy"] >= 0.95 and m["escaped"] == 0 and 0 < m["review_rate"] < 0.6
    assert set(m["per_verdict"]) >= {"ai_wrong", "data_wrong", "belief_wrong"}
    assert world.store.count("eval_runs") == 1


def test_a_change_that_lets_wrong_verdicts_through_fails_the_gate(world):
    world.investigate()
    evals.freeze(world.store, world.cfg)
    evals.run(world.store, world.cfg, "baseline")
    # Corrupt a few labels the way real life does: people later prove some confident verdicts wrong.
    flipped = 0
    for item in world.store.select("eval_set"):
        if item["label"].startswith("ai_wrong") and flipped < 4:
            world.store.update("eval_set", {"item_id": item["item_id"]}, {"label": "data_wrong"})
            flipped += 1
    worse = evals.run(world.store, world.cfg, "the next nightly run")
    assert not worse["passed"] and any("accuracy falls" in r or "skip review" in r or "are now wrong" in r or "labelled cases wrongly" in r for r in worse["reasons"])
    assert evals.baseline(world.store)["accuracy"] > worse["metrics"]["accuracy"]      # a failed run never becomes the baseline


def test_a_proposal_cannot_be_approved_if_it_fails_the_evaluation(world, monkeypatch):
    world.investigate()
    learning._propose(world.store, "threshold", "review_confidence", {"from": 0.7, "to": 0.8}, {"overturned": 2}, {})
    pid = world.store.select("proposals")[0]["proposal_id"]
    monkeypatch.setattr(evals, "run", lambda *a, **k: {"passed": False, "reasons": ["escaped errors rise from 0 to 3"]})
    with pytest.raises(ValueError, match="fails the evaluation"):
        learning.decide_proposal(world.store, world.cfg, pid, "admin@example.invalid", True, "Raise the bar after two overturns.")
    assert world.store.get("proposals", pid)["state"] == "proposed"
    monkeypatch.undo()
    learning.decide_proposal(world.store, world.cfg, pid, "admin@example.invalid", True, "Raise the bar after two overturns.")
    assert world.store.get("proposals", pid)["state"] == "approved"
    assert any(r["subject"] == pid for r in world.store.select("eval_runs"))


# ---- the load test -------------------------------------------------------------------------------

def test_the_load_test_keeps_up_and_loses_nothing(tmp_path):
    from jobs import loadtest
    r = loadtest.run(rate=120, hours=2, workers=3, db=str(tmp_path / "load.db"))
    assert r["kept_up"] and r["set_aside"] == 0 and r["passed"] == (r["escapes"] == 0)       # escapes are held to zero in tests/scenarios
    assert all(h["responses"] >= 120 for h in r["hours_detail"])                  # every response taken, each hour
    assert r["cases_joined"] > 0 and r["cases_opened"] < r["complaints"] + 60     # complaints collapse into fewer problems
    assert r["verdicts_right"] / r["verdicts_checked"] >= 0.93
    assert r["statements_per_investigation_p95"] < 400
