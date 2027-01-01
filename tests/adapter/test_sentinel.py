"""The Sentinel: every check a change calls for is run once, late if need be, and only a broken answer opens a case."""
from datetime import timedelta

import pytest

from agents.sentinel import agent as sentinel
from core import benchmark, breaker, controls, pipeline, queue, util
from core.config import effective
from core.log import set_setting, setting
from core.platform import Answer, Asked, Platform, Unavailable, Verified

TABLE = "main.finance.orders"


class Scripted(Platform):
    """A platform of plain numbers: what is certified now, what Genie One says now, and a change feed."""
    name = "sim"

    def __init__(self, cfg, store, items=19):
        super().__init__(cfg, store)
        self.true = {f"What was metric{i} last year?": 100.0 + i for i in range(items)}
        self.says = dict(self.true)
        self.feed, self.log, self.down = [], [], set()

    def verify(self, question, at=None, asked=None):
        self.log.append(("verify", question))
        if "verify" in self.down or question in self.down:
            raise Unavailable("invented outage")
        v = self.true[question]
        if isinstance(v, Exception):
            raise v
        return v if isinstance(v, Verified) else Verified(v, "sim", None, 0.1)

    def ask(self, question, identity=None, candidate_fix=None):
        self.log.append(("ask", question))
        if "ask" in self.down:
            raise Unavailable("invented outage")
        return Answer(f"It was {self.says[question]}", self.says[question], [TABLE], "agent:finance", cost=0.05)

    def changes(self, since):
        return [dict(c) for c in sorted(self.feed, key=lambda c: c["time"]) if not since or c["time"] > since]

    def change(self, kind="data_update", asset=TABLE, at=None):
        self.feed.append({"asset": asset, "time": util.iso(at), "change_type": kind})

    def checked(self):
        return [q for what, q in self.log if what == "verify"]


@pytest.fixture()
def make(store, cfg):
    def build(items=19, reruns=True):
        set_setting(store, "features", {"reruns": reruns}, "test")
        set_setting(store, "budget", {"rerun_spend_cap_per_day": 10_000}, "test")
        p = Scripted(cfg, store, items)
        for q, v in p.true.items():
            benchmark.add(store, q, v, "correction", [TABLE])
        assert store.count("benchmark") == items
        return p
    return build


@pytest.fixture(autouse=True)
def fresh():
    yield
    util.set_now(None)
    breaker.forget()


def later(hours: float) -> None:
    util.set_now(util.now() + timedelta(hours=hours))


def go(store, cfg, p) -> dict:
    """The hourly job, and then the workers until they find nothing they may do. Cases that were opened are not worked here."""
    def opened():
        return sum((a["detail"] or {}).get("case") == "opened" for a in store.select("activity_log", {"action": "sentinel.check"}))
    before, out = opened(), sentinel.run(store, cfg, p)
    queue.release_ready(store, cfg)
    ran = queue.drain(store, cfg, p, lambda item: pipeline._handle(store, cfg, p, item))
    left = sentinel.backlog(store)["owed"]
    return {**out, "checked": sum(ran.get(k, 0) for k in ("holds", "broke", "unclear", "unverified", "gone")), "failed": ran.get("broke", 0),
            "errors": sum(n for k, n in ran.items() if k.startswith("failed_")), "cases": opened() - before, "pending": left, "waiting_on": next((w["waiting_on"] for w in store.select("work", {"state": "queued"}) if w["waiting_on"]), None)}


def test_blocked_checks_are_all_run_once_when_they_may(make, store, cfg):
    """Nineteen are owed. Earlier only ten were ever looked at, and a change seen while reruns were off was forgotten."""
    p = make(19, reruns=False)
    p.change()
    for i in range(3):
        out = go(store, cfg, p)
        assert (out["changes"], out["checked"], out["pending"]) == (1 if i == 0 else 0, 0, 19) and out["waiting_on"]
    assert not p.log
    set_setting(store, "features", {"reruns": True}, "test")
    out = go(store, cfg, p)
    assert (out["checked"], out["failed"], out["cases"], out["pending"]) == (19, 0, 0, 0)
    assert sorted(p.checked()) == sorted(p.true) and len(set(p.checked())) == 19
    assert go(store, cfg, p)["checked"] == 0 and len(p.checked()) == 19


def test_refreshes_that_come_while_checks_are_blocked_are_one_check(make, store, cfg):
    p = make(19, reruns=False)
    for i in range(10):
        p.change()
        go(store, cfg, p)
    set_setting(store, "features", {"reruns": True}, "test")
    assert go(store, cfg, p)["checked"] == 19


def test_a_normal_refresh_opens_no_case_and_moves_the_figure(make, store, cfg):
    """The data moved and Genie One moved with it. Measured against the old figure, all nineteen would have looked broken."""
    p = make(19)
    p.true = {q: v * 1.4 for q, v in p.true.items()}
    p.says = dict(p.true)
    p.change()
    out = go(store, cfg, p)
    assert (out["checked"], out["failed"], out["cases"]) == (19, 0, 0) and store.count("cases") == 0
    assert {b["question"]: b["verified_value"] for b in store.select("benchmark")} == p.true


def test_one_changed_instruction_among_fifty_refreshes_opens_exactly_one_case(make, store, cfg):
    """Fifty daily refreshes, each moving every figure. After the 31st, one edited instruction makes one answer wrong for good."""
    p, bad, opened, start = make(5), "What was metric3 last year?", [], util.now()
    try:
        for day in range(50):
            util.set_now(start + timedelta(days=day))
            p.true = {q: v * 1.05 for q, v in p.true.items()}
            p.change()
            if day == 31:
                p.change("instruction_change")
            p.says = {q: v * (1.3 if q == bad and day >= 31 else 1.0) for q, v in p.true.items()}
            out = go(store, cfg, p)
            assert out["checked"] == 5
            opened += [day] * out["cases"]
    finally:
        util.set_now(None)
    assert opened == [31]
    (case,) = store.select("cases")
    assert case["trigger"] == "sentinel" and store.get("turns", case["turn_id"])["question"] == bad
    first, later = [a["detail"] for a in store.select("activity_log", {"action": "sentinel.check"}, order="time asc") if a["detail"]["result"] == "broke"][:2]
    assert (first["broken_before"], later["broken_before"], first["case"], later["case"]) == (False, True, "opened", "joined")


def test_a_case_a_person_closed_is_not_opened_again_by_the_next_refresh(make, store, cfg):
    p = make(1)
    (q,) = p.true
    p.says[q] = 1.0
    p.change()
    assert go(store, cfg, p)["cases"] == 1
    (case,) = store.select("cases")
    store.update("cases", {"case_id": case["case_id"]}, {"state": "learn"})
    p.change()
    out = go(store, cfg, p)
    assert (out["failed"], out["cases"], store.count("cases")) == (1, 0, 1)
    p.says[q] = p.true[q]           # it got better, and then broke again: that is news
    p.change()
    assert go(store, cfg, p)["failed"] == 0
    p.says[q] = 2.0
    p.change()
    assert go(store, cfg, p)["cases"] == 1


def test_an_outage_or_a_bad_check_loses_nothing(make, store, cfg):
    p = make(19)
    p.change()
    for p.down in ({"verify"}, {"ask"}):
        out = go(store, cfg, p)
        assert (out["checked"], out["pending"], out["cases"]) == (0, 19, 0) and len(p.log) <= 2 * cfg.get("breaker.failures"), "a few without an answer end the run, and no figure is worked out for an answer that cannot be had"
        p.log.clear()
        later(1)            # the breaker lets one call through again
    p.down = {"What was metric3 last year?"}
    p.true["What was metric7 last year?"] = RuntimeError("a bug, not an outage")
    out = go(store, cfg, p)
    assert (out["checked"], out["errors"], out["pending"]) == (17, 1, 2)
    p.down, p.true["What was metric7 last year?"] = set(), 107.0
    p.log.clear()
    later(1)
    assert go(store, cfg, p)["checked"] == 2 and len(p.checked()) == 2


def test_the_days_budget_and_the_stop_switch_hold_in_the_middle_of_a_run(make, store, cfg):
    p = make(19)
    set_setting(store, "budget", {"rerun_spend_cap_per_day": 1.0}, "test")
    p.change()
    out = go(store, cfg, p)
    assert 0 < out["checked"] < 19 and out["checked"] + out["pending"] == 19 and controls.spent_today(store) < 1.3 and out["waiting_on"]
    set_setting(store, "budget", {"rerun_spend_cap_per_day": 10_000}, "test")
    controls.set_stop(store, True, "admin@example.invalid", "test")
    assert go(store, cfg, p)["checked"] == 0
    controls.set_stop(store, False, "admin@example.invalid", "test")
    go(store, cfg, p)
    assert len(p.checked()) == len(set(p.checked())) == 19


def test_a_run_that_dies_half_way_owes_the_rest(make, store, cfg, monkeypatch):
    p, real = make(19), sentinel.activity

    def dies(store, actor, action, *a, **k):
        if action == "sentinel.change":
            raise KeyboardInterrupt
        return real(store, actor, action, *a, **k)
    p.change()
    monkeypatch.setattr(sentinel, "activity", dies)
    with pytest.raises(KeyboardInterrupt):
        go(store, cfg, p)
    monkeypatch.setattr(sentinel, "activity", real)
    assert setting(store, "sentinel.watermark") is None
    ask, calls = p.ask, []

    def killed(*a, **k):
        calls.append(a)
        if len(calls) == 10:
            raise KeyboardInterrupt
        return ask(*a, **k)
    p.ask = killed
    with pytest.raises(KeyboardInterrupt):
        go(store, cfg, p)
    done = store.count("work", {"state": "done"})
    p.ask = ask
    assert done == 3 and store.count("work", {"state": "leased"}) == 1
    assert go(store, cfg, p)["checked"] == 15, "the one in the dead run's hands is still held"
    ran = []
    for _ in range(3):      # its lease ends, and it is tried again a little later
        later(1)
        ran.append(go(store, cfg, p)["checked"])
    assert sum(ran) == 1 and len(p.checked()) == len(set(p.checked())) + 1


def test_a_change_that_reaches_the_feed_late_is_still_seen(make, store, cfg):
    p, now = make(2), util.now()
    p.change(at=now)
    assert go(store, cfg, p)["changes"] == 1
    p.change("schema_change", at=now - timedelta(minutes=10))
    assert (go(store, cfg, p)["changes"], go(store, cfg, p)["changes"]) == (1, 0)
    p.change(at=now + timedelta(days=30))           # a clock that is wrong must not hide a month of changes
    assert go(store, cfg, p)["changes"] == 1
    p.change(at=util.now())
    assert go(store, cfg, p)["changes"] == 1


def test_a_check_that_measured_something_else_retires_and_opens_nothing(make, store, cfg):
    p = make(3)
    q = list(p.true)
    p.true[q[0]], p.true[q[1]] = Verified(None, "sim", "route_failed", 0.1), Verified(None, "sim", "no_route")
    p.change()
    out = go(store, cfg, p)
    assert (out["checked"], out["failed"], out["errors"], out["pending"]) == (2, 0, 1, 1), "a checker that failed has checked nothing"
    assert store.count("benchmark", {"state": "active"}) == 3, "one check does not see whether the checker can compute anything"
    benchmark.reverify(store, cfg, p, max_age_days=0)           # the weekly run retires what cannot be computed
    assert {b["question"]: b["state"] for b in store.select("benchmark")} == {q[0]: "active", q[1]: "retired", q[2]: "active"}


def test_a_check_the_checker_failed_at_is_still_owed(make, store, cfg):
    """An edited instruction breaks three answers while the checker is broken or held back. It recovers: all three are found."""
    for i, (reply, waits) in enumerate(((Verified(None, "sim", "route_failed", 0.1), None), (Verified(50.0, "sim", None, 0.1, segment="south"), None), (Verified(None, "sim", "not_cleared"), queue.CHECKER))):
        for t in ("benchmark", "work", "cases", "activity_log", "settings", "turns"):
            store._run(f"DELETE FROM {store._table(t)}", [])
        p = make(3)
        right, p.says, p.true = p.true, dict.fromkeys(p.true, 1.0), dict.fromkeys(p.true, reply)
        p.resolve = lambda turns: Asked(turns[-1]["question"], segment="north")
        p.change("instruction_change")
        out = go(store, cfg, p)
        assert (out["checked"], out["pending"], out.get("waiting_on")) == (0, 3, waits) and not [x for x in p.log if x[0] == "ask"]
        p.true = right
        later(2)
        out = go(store, cfg, p)
        assert (out["changes"], out["checked"], out["cases"], out["pending"]) == (0, 3, 3, 0), i


def test_a_check_that_keeps_failing_is_set_aside_and_a_person_is_told(make, store, cfg):
    p, now, tried = make(2), util.now(), []
    bad = "What was metric0 last year?"
    p.true[bad] = Verified(None, "sim", "route_failed", 0.1)
    p.change()
    try:
        for hour in range(24):
            util.set_now(now + timedelta(hours=hour))
            n = len(p.checked())
            go(store, cfg, p)
            tried += [hour] if bad in p.checked()[n:] else []
        assert tried == [0, 1, 3, 7], "later each time, and not for ever"
        assert store.count("work", {"state": "dead"}) == 1 and [a["kind"] for a in store.select("alerts")] == ["work_dead"]
        assert sentinel.backlog(store)["owed"] == 0
        p.true[bad] = 100.0
        queue.retry(store, store.select("work", {"state": "dead"})[0]["work_id"], "admin@example.invalid")          # a person puts it back
        assert go(store, cfg, p)["checked"] == 1
    finally:
        util.set_now(None)


def test_a_check_waits_while_no_checker_is_switched_on(make, store, cfg, monkeypatch):
    p = make(2)
    p.change()
    with monkeypatch.context() as patch:
        patch.setattr(benchmark, "can_check", lambda cfg: False)
        out = go(store, cfg, p)
    assert (out["checked"], out["pending"], out["waiting_on"]) == (0, 2, queue.CHECKER) and not p.log
    later(2)
    assert go(store, cfg, p)["checked"] == 2


def test_a_change_while_its_check_is_running_is_checked_again(make, store, cfg):
    p, real = make(1), Scripted.ask

    def ask(*a, **k):
        if len(p.feed) == 1:
            p.change("instruction_change", at=util.now() + timedelta(seconds=1))
            sentinel.owe(store, [{**p.feed[-1], "mark": "second"}])
        return real(p, *a, **k)
    p.ask = ask
    p.change()
    assert go(store, cfg, p)["checked"] == 2 and len(p.checked()) == 2


def closed_once(store, cfg, p, q, says):
    p.says[q] = says
    p.change()
    assert go(store, cfg, p)["cases"] == 1
    (case,) = store.select("cases")
    store.update("cases", {"case_id": case["case_id"]}, {"state": "learn"})


def test_another_fault_in_a_question_a_person_closed_is_news(make, store, cfg):
    p = make(1)
    (q,) = p.true
    closed_once(store, cfg, p, q, 97.0)
    for true, says, cases in ((100.0, 97.0, 0), (140.0, 97.0 * 1.4, 0), (100.0, 97.5, 0), (100.0, 5.0, 1)):       # the same figure, as far off after a refresh, nearly the same; and another fault
        p.true[q], p.says[q] = true, says
        p.change("instruction_change")
        out = go(store, cfg, p)
        assert (out["failed"], out["cases"]) == (1, cases), (true, says)


def test_a_fault_that_grows_a_little_each_day_is_news_in_the_end(make, store, cfg):
    p = make(1)
    (q,) = p.true
    closed_once(store, cfg, p, q, 97.0)
    opened = []
    for day in range(1, 7):
        p.says[q] = 97.0 * 0.99 ** day
        p.change()
        opened.append(go(store, cfg, p)["cases"])
    assert opened[0] == 0 and 1 in opened


def test_an_answer_that_fails_in_the_same_words_is_the_same_fault(make, store, cfg):
    p = make(1)
    (q,) = p.true
    said = ["TIMEOUT after 120 s, request 81ab"]
    p.ask = lambda *a, **k: Answer("", None, [], None, "error", said[0], cost=0.05)
    p.change()
    assert go(store, cfg, p)["cases"] == 1
    store.update("cases", {"state": ("!=", "learn")}, {"state": "learn"})
    for said[0], cases in (("TIMEOUT after 121 s, request 9c2f", 0), ("PERMISSION_DENIED on a table", 1)):
        p.change()
        assert go(store, cfg, p)["cases"] == cases, said


def test_the_riskiest_question_is_checked_first(make, store, cfg):
    p = make(6)
    bad = store.select("benchmark", {"question": "What was metric4 last year?"})[0]
    store.insert("cases", {"case_id": "c_old", "trigger": "thumbs_down", "state": "learn", "pattern_key": bad["pattern_key"], "cause": "ai_wrong", "turn_ids": [], "opened_at": util.iso(), "updated_at": util.iso()})
    p.change()
    go(store, cfg, p)
    assert p.checked()[0] == bad["question"]


def test_the_job_only_owes_and_a_check_may_run_twice(make, store, cfg):
    p = make(4)
    p.change()
    out = sentinel.run(store, cfg, p)
    assert out["pending"] == 4 and not p.log
    p.says["What was metric2 last year?"] = 5.0
    rows = queue.claim(store, effective(cfg, store), "w1", 10)
    assert len(rows) == 4 and sorted(sentinel.run_check(store, cfg, p, r) for r in rows) == ["broke", "holds", "holds", "holds"]
    assert [sentinel.run_check(store, cfg, p, r) for r in rows].count("broke") == 1 and store.count("cases") == 1 and store.count("turns") == 1, "run twice, nothing is added"
    set_setting(store, "features", {"reruns": False}, "test")
    with pytest.raises(sentinel.Blocked) as e:
        sentinel.run_check(store, cfg, p, rows[0])
    assert isinstance(e.value, Unavailable) and e.value.dependency == "reruns"
