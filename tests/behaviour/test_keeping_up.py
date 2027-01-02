"""The health reading counted again by hand from the rows behind it, and when a target counts as missed."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from agents.sentinel import agent as sentinel
from core import breaker, controls, health, util
from core.log import set_setting
from tests.behaviour.desk import START, Board

NOW = START + timedelta(days=3)


class Ward(Board):
    def __init__(self):
        super().__init__()
        util.set_now(NOW)

    def at(self, **before):
        return util.iso(NOW - timedelta(**before))

    def snap(self, **kw):
        return health.snapshot(self.store, self.cfg, **kw)


@pytest.fixture
def owed(monkeypatch):
    left = {"owed": 0, "oldest_hours": 0.0}
    monkeypatch.setattr(sentinel, "backlog", lambda store: dict(left))
    monkeypatch.setattr(controls, "reruns_allowed", lambda store, cfg, **kw: left.get("why"))
    return left


def test_an_empty_board(owed):
    s = Ward().snap()
    assert s["intake"] == {"responses": 0, "per_hour_peak": 0, "cases_opened": 0, "complaints_grouped": 0, "grouping_ratio": None, "joined_by_similarity": 0, "minutes_since_last_run": None, "ever_ran": False} and set(s["latency"].values()) == {None, 0} and s["queue"]["oldest_queued_minutes"] == 0 and s["cost"]["per_investigation"] is None and s["cost"]["total"] == 0 and s["watches"] == {"ended_not_read": 0, "longest_hours": 0.0, "fixes": []}
    assert len(s["series"]) == 24 and [x["hour"] for x in s["series"]][::23] == ["2026-11-04T10", "2026-11-05T09"] and len(Ward().snap(hours=5)["series"]) == 5


def test_what_came_in(owed):
    b = Ward()
    for h in (0, 1, 1, 1, 23, 24, 25):
        b.add("turns_redacted", time=b.at(hours=h))
    b.add("cases", state="learn", planted=False, opened_at=b.at(hours=1), turn_ids=["a", "b", "c"]), b.add("cases", state="learn", planted=False, opened_at=b.at(hours=2), turn_ids=["d"]), b.add("cases", state="learn", planted=True, opened_at=b.at(hours=2), turn_ids=["e", "f"]), b.add("cases", state="learn", planted=False, opened_at=b.at(hours=30), turn_ids=["g"])
    b.add("clusters", joined_by_similarity=2, updated_at=b.at(hours=3)), b.add("clusters", joined_by_similarity=None, updated_at=b.at(hours=3)), b.add("clusters", joined_by_similarity=9, updated_at=b.at(hours=30))
    b.add("activity_log", action="intake.run", time=b.at(minutes=90), detail={"turns": 3}), b.add("activity_log", action="intake.run", time=b.at(minutes=5), detail={"skipped": "x"})
    s = b.snap()
    assert s["intake"] == {"responses": 6, "per_hour_peak": 3, "cases_opened": 2, "complaints_grouped": 4, "grouping_ratio": 2.0, "joined_by_similarity": 2, "minutes_since_last_run": 90.0, "ever_ran": True}
    assert [(x["responses"], x["cases"]) for x in s["series"]][-3:] == [(0, 1), (3, 1), (1, 0)] and s["series"][0]["responses"] == 1


def test_attempts_and_what_waits(owed):
    b = Ward()
    run = lambda subject, result, ms, n, h=1: b.add("work_runs", subject=subject, result=result, duration_ms=ms, statements=n, finished_at=b.at(hours=h))  # noqa: E731
    for k in range(1, 21):
        run(f"case_{k}", "done", k * 100, 50 + k)
    run("case_1", "done", 9999, 50), run("case_2", "failed", 5, 500), run("case_3", "postponed", 5, 500), run("case_4", "done", 7, 900, h=30), run("case_5", "done", 7, None)
    w = lambda state, **kw: b.add("work", state=state, **{"kind": "advance", "created_at": b.at(hours=4), "updated_at": b.at(hours=4), **kw})  # noqa: E731
    w("queued", subject="c1", not_before=b.at(minutes=-5)), w("queued", subject="c2", not_before=b.at(minutes=5), waiting_on="genie_one", created_at=b.at(hours=6)), w("queued", subject="b1", kind="bench", waiting_on="genie_one"), w("leased", subject="c3"), w("dead", subject="c4", attempts=3, error="E", error_ref="r"), w("dead", subject="b2", kind="bench", updated_at=b.at(hours=5)), w("done", subject="c5"), w("queued", subject="c6", waiting_on="odd_thing", created_at=b.at(hours=2))
    b.add("breakers", dependency="genie_one", state="open", failures=5, changed_at=b.at(hours=6), open_until=b.at(hours=-1)), breaker._of(b.store).read(fresh=True)
    s = b.snap()
    assert s["queue"] == {"queued": 4, "leased": 1, "set_aside": 2, "cases_set_aside": 1, "done": 22, "waiting_cases": 0, "oldest_queued_minutes": 0.0, "retries": 1, "postponed": 1, "waiting_on_a_dependency": 2, "longest_on_a_dependency_hours": 6.0, "waiting_to_retry": 1}
    assert (s["latency"]["work_p50_ms"], s["latency"]["work_p95_ms"], s["cost"]["statements_p50"], s["cost"]["statements_p95"]) == (1100, 1900, 61, 69) and [x["worked"] for x in s["series"]][-2] == 22 and s["checks"]["set_aside"] == 1
    assert [(x["case_id"], x["label"]) for x in s["waiting_for"]] == [("c2", "Genie One"), ("c6", "odd_thing")] and [(x["label"], x["case_id"], x["attempts"], x["error"], x["error_ref"]) for x in s["set_aside"]] == [("c4", "c4", 3, "E", "r"), ("b2", "", None, None, None)] and [(d["name"], d["label"], d["cases_waiting"]) for d in s["dependencies"]] == [("genie_one", "Genie One", 1)]


def test_what_has_waited_longest_for_somebody_else_comes_first(owed):
    b = Ward()
    for name, hours in (("a", 2), ("b", 9), ("c", 1), ("d", 5)):
        b.add("work", kind="advance", state="queued", subject=name, waiting_on="genie_one", created_at=b.at(hours=hours), updated_at=b.at())
    assert [x["case_id"] for x in b.snap()["waiting_for"]] == ["b", "d", "a", "c"]


@pytest.mark.parametrize("state, work, counts", [("investigate", None, True), ("investigate", {"state": "queued"}, True), ("investigate", {"state": "leased"}, True), ("investigate", {"state": "dead"}, False), ("investigate", {"state": "done"}, False), ("investigate", {"state": "queued", "waiting_on": "models"}, False), ("open", None, True), ("close", None, True), ("learn", None, False), ("review", None, True), ("review", {"state": "queued"}, True), ("review", {"state": "done", "seen": "old"}, False), ("review", {"state": "queued", "waiting_on": "models"}, False),
                                                 ("prove", {"state": "done", "seen": "old"}, True), ("prove", {"state": "done", "seen": "now"}, False), ("prove", {"state": "dead", "seen": "old"}, False)])
def test_the_oldest_case_that_should_be_moving(owed, state, work, counts):
    b = Ward()
    c = b.add("cases", state=state, planted=False, opened_at=b.at(hours=5), updated_at=b.at(minutes=90), turn_ids=[])
    b.add("fixes", case_id=c["case_id"], state="approved")
    if work:
        b.add("work", kind="advance", subject=c["case_id"], created_at=b.at(hours=5), **{**work, **({"seen": f"prove@{c['updated_at']}"} if work.get("seen") == "now" else {})})
    q = b.snap()["queue"]
    assert (q["oldest_queued_minutes"], q["waiting_cases"]) == ((90.0, 1) if counts else (0.0, 0))


@pytest.mark.parametrize("minutes, fix, stuck", [(31, None, True), (30, None, False), (31, "approved", False), (31, "failed", False), (31, "confirmed", True), (31, "rejected", True), (31, "check_at_target", False)])
def test_a_case_with_nothing_left_to_do_is_stuck_after_half_an_hour(owed, minutes, fix, stuck):
    b = Ward()
    c = b.add("cases", state="prove", planted=False, opened_at=b.at(hours=5), updated_at=b.at(minutes=minutes), turn_ids=[])
    b.add("work", kind="advance", subject=c["case_id"], state="done", seen=f"prove@{c['updated_at']}")
    if fix:
        b.add("fixes", case_id=c["case_id"], state=fix)
    assert b.snap()["queue"]["waiting_cases"] == int(stuck)


def test_how_long_a_verdict_took(owed):
    b = Ward()
    for k, (minutes, more) in enumerate([(10, {}), (20, {}), (300, {"late": True}), (40, {"earlier": True})]):
        c = b.add("cases", case_id=f"c{k}", state="learn", planted=False, opened_at=b.at(hours=8), updated_at=b.at(hours=1), turn_ids=[])
        b.add("verdicts", case_id=c["case_id"], created_at=b.at(hours=8, minutes=-minutes)), b.add("verdicts", case_id=c["case_id"], created_at=b.at(hours=1))
        if more.get("late"):
            b.add("work_runs", subject=c["case_id"], result="postponed", finished_at=b.at(hours=5))
        if more.get("earlier"):
            b.add("verdicts", case_id=c["case_id"], created_at=b.at(hours=30))
    b.add("verdicts", case_id="gone", created_at=b.at(hours=2))
    la = b.snap()["latency"]
    assert (la["time_to_verdict_p50_minutes"], la["time_to_verdict_p95_minutes"], la["held_up_by_an_outage"], la["time_to_verdict_p95_minutes_not_held_up"]) == (20.0, 300.0, 1, 20.0)


def test_what_it_cost_and_which_watches_ended(owed):
    b = Ward()
    for h, p in ((1, {"cost": 0.5, "hold": True}), (2, {"cost": 0.25}), (3, {}), (30, {"cost": 99, "hold": True})):
        b.add("messages", kind="handoff", time=b.at(hours=h), payload=p)
    b.add("messages", kind="learn", time=b.at(hours=1), payload={"cost": 7})
    for k, h in ((1, 30), (2, 50), (3, -1)):
        b.add("fixes", fix_id=f"f{k}", state="watching", watch_until=b.at(hours=h))
    b.add("fixes", state="check_at_target"), b.add("fixes", state="confirmed", watch_until=b.at(hours=99))
    s = b.snap()
    assert (s["cost"]["investigations"], s["cost"]["per_investigation"], s["cost"]["total"], s["cost"]["held_for_person_share"]) == (3, 0.25, 0.75, 0.333) and s["watches"] == {"ended_not_read": 2, "longest_hours": 50.0, "fixes": ["f2", "f1"]} and s["check_at_target"] == 1


def test_shares_of_a_list():
    assert health._pct([], 0.5) is None and [health._pct(v, q) for v, q in (([3, 1, 2], 0.5), ([1, 2], 0.5), ([5], 0.95), (list(range(101)), 0.95), ([1, 2, 3, 4], 0.0), ([1, 2, 3, 4], 1.0), ([1.239], 0.5))] == [2, 2, 5, 95, 1, 4, 1.24]


# ---- targets --------------------------------------------------------------------------------------------------------------
def settings(**kw):
    slo = {"intake_age_minutes": 60, "time_to_verdict_p95_minutes": 30, "oldest_queued_minutes": 45, "set_aside_max": 0, "held_for_person_share_max": 0.4, "design_rate_per_hour": 100}
    return SimpleNamespace(sim=kw.pop("sim", False), get=lambda key, d=None: {"slo": {**slo, **kw}, "queue.max_wait_hours": 12}.get(key, d))


def reading(**kw):
    s = {"intake": {"ever_ran": True, "minutes_since_last_run": 60, "per_hour_peak": 100}, "latency": {"time_to_verdict_p95_minutes_not_held_up": 30}, "queue": {"oldest_queued_minutes": 45, "longest_on_a_dependency_hours": 12, "cases_set_aside": 0}, "checks": {"waiting_on": None, "oldest_hours": 12, "set_aside": 0}, "watches": {"longest_hours": 24}, "reconciler": {"broken": {}}, "cost": {"held_for_person_share": 0.4}}
    for path, v in kw.items():
        part, key = path.split("__")
        s[part][key] = v
    return s


def missed(snap, **kw):
    return [t["name"].split(",")[0] for t in health.targets(settings(**kw), snap) if t["ok"] is False]


@pytest.mark.parametrize("change, name", [({"intake__minutes_since_last_run": 61}, "Minutes since intake"), ({"intake__ever_ran": False}, "Minutes since intake"), ({"intake__per_hour_peak": 101}, "Peak responses"), ({"latency__time_to_verdict_p95_minutes_not_held_up": 31}, "Time to a verdict"), ({"queue__oldest_queued_minutes": 46}, "Oldest case waiting"), ({"queue__longest_on_a_dependency_hours": 13}, "Longest a case has waited"),
                                          ({"queue__cases_set_aside": 1}, "Cases set aside"), ({"checks__oldest_hours": 13}, "Longest a check"), ({"checks__oldest_hours": 13, "checks__waiting_on": "no_checker"}, "Longest a check"), ({"checks__set_aside": 1}, "Checks of benchmark"), ({"watches__longest_hours": 24.1}, "Longest a fix"), ({"reconciler__broken": {"x": [1]}}, "Records that do not"), ({"cost__held_for_person_share": 0.41}, "Share of investigations")])
def test_a_target_is_missed_just_above_it(change, name):
    assert missed(reading()) == [] and len(health.targets(settings(), reading())) == 11
    got = missed(reading(**change))
    assert len(got) == 1 and got[0].startswith(name)


def test_what_is_no_target():
    assert missed(reading(checks__oldest_hours=99, checks__waiting_on="reruns are off")) == [] and missed(reading(intake__ever_ran=False), sim=True) == [] and len(health.targets(settings(sim=True), reading())) == 10 and len(health.targets(settings(set_aside_max=None), reading(queue__cases_set_aside=9))) == 9
    none = health.targets(settings(), reading(cost__held_for_person_share=None, latency__time_to_verdict_p95_minutes_not_held_up=None))
    assert [t["ok"] for t in none].count(None) == 2 and [t["target"] for t in health.targets(settings(watch_overdue_hours=5), reading()) if t["name"].startswith("Longest a fix")] == [5]


def test_a_share_of_a_few_investigations_is_no_finding():
    """Two of three held is no fault of anybody: it raised an alert nearly every day."""
    share = lambda n: next(t for t in health.targets(settings(), reading(cost__held_for_person_share=0.9, cost__investigations=n)) if t["unit"] == "share")  # noqa: E731
    assert (share(19)["ok"], share(19)["actual"]) == (None, None) and "19 of the 20" in share(19)["note"]
    assert share(20)["ok"] is False and share(20)["note"] is None and share(0)["note"] is None


def test_why_checks_wait(owed):
    b = Ward()
    b.add("work", kind=sentinel.KIND, state="queued", waiting_on="checker")
    assert b.snap()["checks"]["waiting_on"] is None
    owed.update(owed=2, oldest_hours=3.0)
    assert b.snap()["checks"] == {"owed": 2, "oldest_hours": 3.0, "waiting_on": "no_checker", "set_aside": 0}
    owed["why"] = "reruns are off"
    assert b.snap()["checks"]["waiting_on"] == "reruns are off"
    b.store.update("work", {}, {"waiting_on": None})
    owed["why"] = None
    assert b.snap()["checks"]["waiting_on"] is None


def test_a_missed_target_is_told_once_a_day(owed):
    b = Ward()
    b.add("work", kind="advance", subject="c", state="dead", updated_at=b.at(hours=1))
    set_setting(b.store, "reconcile.last", {"at": b.at(hours=1), "broken": {"two": ["case_1"]}, "repaired": {"x": 1}}, "x")
    first = health.check(b.store, b.cfg)
    assert any(x.startswith("Cases set aside") for x in first["breached"]) and len(first["breached"]) == 2 and {a["kind"] for a in b.alerts()} == {"service_target"} and len(b.alerts()) == 2 and "is 1 " in b.alerts()[0]["message"] and "target of 0 " in b.alerts()[0]["message"]
    util.set_now(NOW + timedelta(hours=14))
    health.check(b.store, b.cfg)
    assert len(b.alerts()) == 2, "the same day"
    util.set_now(NOW + timedelta(hours=16))
    health.check(b.store, b.cfg)
    assert len(b.alerts()) >= 4
    numbers = {m["name"]: m["value"] for m in b.store.select("metrics", {"at": util.iso(NOW)})}
    assert numbers["queue.set_aside"] == 1 and "intake.ever_ran" not in numbers and "latency.work_p50_ms" not in numbers and b.snap()["reconciler"]["repaired"] == {"x": 1}
