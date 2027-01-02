"""Checks nobody asked for: the questions the Sentinel puts again when a table changes, the verdicts the Auditor draws for a second
look, and what a person's ruling does to a case."""
import random

import pytest

from agents.auditor import agent as auditor
from agents.sentinel import agent as sentinel
from board.schema import SUB_CAUSES
from core import breaker, controls, duties, learning, review, stats, util
from core.log import set_setting, setting
from core.platform import Answer, Asked, Platform, Verified
from tests.behaviour.desk import WHY, Board

Q = "What was net revenue last month?"


class World(Platform):
    """A feed of changes, a checker and a Genie One that say what a test sets."""
    def __init__(self, cfg, store):
        super().__init__(cfg, store)
        self.feed, self.since, self.check, self.said, self.asked, self.checked = [], [], Verified(100.0, "sim", None, 0.5), [], 0, 0

    def changes(self, since=None):
        self.since.append(since)
        return [dict(c) for c in self.feed if since is None or c["time"] > since]

    def resolve(self, turns):
        return Asked(turns[0]["question"])

    def verify(self, question, at=None, asked=None):
        self.checked += 1
        return self.check

    def ask(self, question, identity=None, fix=None):
        v = self.said[self.asked % len(self.said)] if self.said else 100.0
        self.asked += 1
        return Answer(f"Net revenue was ${v:,.2f}." if v is not None else "I cannot say.", value=v, status="ok", cited_assets=["a.b"], cost=0.1)


@pytest.fixture()
def b():
    b = Board(reruns=True)
    b.p = World(b.cfg, b.store)
    b.item = lambda k=0, **kw: b.add("benchmark", **{"benchmark_id": f"bm_{k}", "question": Q, "pattern_key": f"k{k}", "verified_value": 100.0, "assets": ["a.b"], "state": "active", "last_verified": util.iso(), **kw})
    b.change = lambda asset="a.b", kind="write", **ago: b.p.feed.append({"asset": asset, "time": util.ago(**ago) if ago else util.iso(), "change_type": kind})
    b.run = lambda: sentinel.run(b.store, b.cfg, b.p)
    b.owed = lambda: {w["subject"]: w["state"] for w in b.store.select("work", {"kind": sentinel.KIND})}
    b.try_ = lambda subject="bm_0@a.b": sentinel.run_check(b.store, b.cfg, b.p, {"subject": subject})
    return b


# ---- a change, and what it owes ------------------------------------------------------------------------------------------------
def test_a_change_owes_a_check_of_each_question_that_reads_the_table(b):
    b.item(0), b.item(1, assets=["a.b", "c.d"]), b.item(2, assets=["c.d"]), b.item(3, state="retired"), b.item(4, assets=None)
    b.change(hours=2), b.change(hours=1)
    assert b.run() == {"changes": 2, "pending": 2, "oldest_hours": 0.0} and b.owed() == {"bm_0@a.b": "queued", "bm_1@a.b": "queued"}
    entry, = b.log("sentinel.change")
    assert (entry["subject"], entry["detail"]["changes"], entry["detail"]["benchmark_items"], entry["detail"]["type"]) == ("a.b", 2, 2, "write") and setting(b.store, "sentinel.watermark") == util.ago(hours=1)
    assert b.later(hours=3).run() == {"changes": 0, "pending": 2, "oldest_hours": 3.0} and len(b.log("sentinel.change")) == 1, "the newest change is read again, and known"
    b.change(asset="c.d")
    assert b.run()["changes"] == 1 and set(b.owed()) == {"bm_0@a.b", "bm_1@a.b", "bm_1@c.d", "bm_2@c.d"} and len(b.log("sentinel.run")) == 3


def test_the_feed_is_read_a_little_behind_its_mark(b):
    b.item(0), b.change(), b.run()
    late = {"asset": "x.y", "time": util.ago(minutes=29), "change_type": "write"}
    b.p.feed.append(late)
    assert b.run()["changes"] == 1 and b.p.since == [None, util.ago(minutes=30)] and b.run()["changes"] == 0
    b.p.feed.append({"asset": "a.b", "time": util.ago(hours=-5), "change_type": "write"})
    b.run()
    assert setting(b.store, "sentinel.watermark") == util.iso(), "a row dated in the future does not move the mark past what is still to come"
    b.p.feed.clear()
    assert b.later(hours=1).run()["changes"] == 0 and setting(b.store, "sentinel.watermark") == util.ago(hours=1)


def test_ten_refreshes_owe_one_check(b):
    b.item(0)
    w = lambda state: b.store.update("work", {"subject": "bm_0@a.b"}, {"state": state, "attempts": 3, "error": "x", "priority": 9.0, "waiting_on": "y"})  # noqa: E731
    b.change(), b.run(), b.later(hours=1), b.change(), b.run()
    row, = b.store.select("work")
    assert row["attempts"] == 0 and row["created_at"] == util.ago(hours=1)
    w("done"), b.later(hours=1), b.change(), b.run()
    row, = b.store.select("work")
    assert (row["state"], row["attempts"], row["error"], row["waiting_on"], row["created_at"]) == ("queued", 0, None, None, util.iso()) and row["priority"] < 9
    w("leased"), b.later(hours=1), b.change(), b.run()
    assert len(b.owed()) == 2 and sum("#" in s for s in b.owed()) == 1, "a check that had begun says nothing about a later change"
    assert sentinel.owe(b.store, []) == {} and sentinel.backlog(Board().store) == {"owed": 0, "oldest_hours": 0.0}


def test_the_question_that_matters_most_is_checked_first(b):
    for k in range(4):
        b.item(k)
    for key, days in (("k1", 1), ("k1", 14), ("k2", 15)):
        b.add("turns", pattern_key=key, time=util.ago(days=days))
    b.add("cases", pattern_key="k2", cause="ai_wrong"), b.add("cases", pattern_key="k3", cause="data_wrong")
    b.change(), b.run()
    assert {w["subject"][:4]: round(w["priority"], 3) for w in b.store.select("work")} == {"bm_0": 1.0, "bm_1": 1.4, "bm_2": 3.0, "bm_3": 1.5} and sentinel._risk(b.store, []) == {}


def test_a_run_says_what_the_checks_wait_for(b):
    b.item(0), controls.set_stop(b.store, True, "ann", WHY)
    assert "waiting_on" not in b.run()
    b.change()
    assert b.run()["waiting_on"] == "stopped"


# ---- one check --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("fresh, answers, result, figure", [(100.0, [100.0], "holds", "same"), (150.0, [150.0], "holds", "moved"), (150.0, [100.0], "broke", "moved"), (100.0, [100.0, 100.0, 50.0], "holds", "same"), (100.0, [50.0, 50.0, 100.0], "broke", "same"), (100.0, [None], "unclear", "same")])
def test_what_comes_of_a_check(b, fresh, answers, result, figure):
    b.item(0)
    b.p.check, b.p.said = Verified(fresh, "sim", None, 0.5), answers
    assert b.try_() == result
    e, = b.log("sentinel.check")
    assert (e["subject"], e["detail"]["result"], e["detail"]["figure"], e["detail"]["before"], e["detail"]["after"], e["detail"]["asset"]) == ("bm_0", result, figure, 100.0, fresh, "a.b") and e["cost"] == pytest.approx(0.8) and b.p.asked == 3
    assert b.store.count("cases") == (result == "broke") and b.store.get("benchmark", "bm_0")["verified_value"] == fresh


def test_the_case_of_an_answer_that_broke(b):
    b.item(0), b.change(), b.run()
    b.p.said = [50.0]
    b.try_(), b.try_("bm_0@a.b#abc")
    c, = b.store.select("cases")
    t = b.store.get("turns", c["turn_id"])
    assert c["trigger"] == "sentinel" and not c["planted"] and t["turn_id"].startswith("sentinel_") and "50.00" in t["answer"] and t["question"] == Q and t["cited_assets"] == ["a.b"] and t["person_hash"] is None and t["pattern_key"] == "k0"
    d = [x["detail"] for x in b.log("sentinel.check")]
    assert all(x["case_id"] == c["case_id"] for x in d) and [x["broken_before"] for x in d] == [False, True] and [x["old_figure"] for x in d] == [False, False] and d[0]["fault"]["said"] == 50.0 and d[0]["fault"]["of"] == 100.0


def test_an_answer_that_still_gives_the_old_figure(b):
    b.item(0)
    b.p.check, b.p.said = Verified(150.0, "sim", None, 0.0), [101.0]
    b.try_()
    assert b.log("sentinel.check")[0]["detail"]["old_figure"] is True


def closed(b, said=50.0, **fix):
    """A break that a person looked at and closed."""
    b.item(0)
    b.p.said = [said]
    b.try_()
    c, = b.store.select("cases")
    b.store.update("cases", {"case_id": c["case_id"]}, {"state": "learn", "closed_at": util.iso()})
    if fix:
        b.fix(c, **fix)
    b.later(days=1), b.change(), b.run(), b.later(minutes=1)
    return c


@pytest.mark.parametrize("now, of, known", [(50.0, 100.0, True), (50.5, 100.0, True), (70.0, 100.0, False), (100.0, 200.0, True), (None, 100.0, False)])
def test_a_break_a_person_closed_is_not_opened_at_each_refresh(b, now, of, known):
    """The same wrong figure, or one as far off as before, is the break they saw."""
    c = closed(b)
    b.p.said, b.p.check = [now], Verified(of, "sim", None, 0.0)
    got = b.try_()
    last = b.log("sentinel.check")[-1]["detail"]
    assert (last.get("case") == "known") is known and (b.get(c, "cases")["state"] == "learn" and b.store.count("cases") == 1 or not known)
    if known:
        assert last["fault"] == b.log("sentinel.check")[0]["detail"]["fault"] and last["case_id"] == c["case_id"], "what they saw stays the measure"
    assert got == ("broke" if now is not None else "unclear")


def test_a_break_that_comes_back_after_a_fix_is_news(b):
    closed(b, state="watching", handed_off_at=util.iso())
    b.try_()
    assert b.log("sentinel.check")[-1]["detail"]["case"] != "known"


def test_when_two_wrong_answers_are_one_fault():
    f = lambda said, of, words="w": {"said": said, "of": of, "words": words}  # noqa: E731
    same = lambda a, b: sentinel._same_fault(a, b, 0.02)  # noqa: E731
    assert same(f(5, 10), f(5.05, 99)) and same(f(5, 10), f(50, 100)) and not same(f(5, 10), f(60, 100)) and not same(f(5, 0), f(6, 0)) and not same(f(5, 10), f(6, None))
    assert same(f(None, 1), f(None, 2)) and not same(f(None, 1), f(None, 1, "v")) and not same(f(None, 1), f(5, 1)) and not same(f(5, 1), f(None, 1)) and not same(None, f(5, 1)) and not same({}, f(None, 1, None))


def test_a_check_that_may_not_run_now(b, monkeypatch):
    assert b.try_() == "gone" and b.try_("") == "gone"
    b.item(0), b.item(1, state="retired")
    assert b.try_("bm_1@a.b") == "gone"
    controls.set_stop(b.store, True, "ann", WHY)
    with pytest.raises(sentinel.Blocked) as e:
        b.try_()
    assert e.value.dependency == "reruns" and str(e.value) == "stopped" and b.p.checked == 0
    controls.set_stop(b.store, False, "ann", WHY)
    monkeypatch.setattr(sentinel.benchmark, "can_check", lambda cfg: False)
    with pytest.raises(sentinel.Blocked) as e:
        b.try_()
    assert e.value.dependency == "verifier" and b.p.checked == 0
    monkeypatch.undo()
    monkeypatch.setattr(sentinel.breaker, "status", lambda store: {"genie_one": {"due": False}})
    with pytest.raises(breaker.Open):
        b.try_()
    assert b.p.checked == 0 and b.log("sentinel.check") == []
    monkeypatch.setattr(sentinel.breaker, "status", lambda store: {"genie_one": {"due": True}, "verifier": {"due": False}})
    assert b.try_() == "holds"


@pytest.mark.parametrize("reason, figure, error", [("no_route", "not_computed", None), ("not_cleared", None, sentinel.Blocked), ("failed", "unsettled", sentinel.Unsettled), (None, "unsettled", sentinel.Unsettled)])
def test_a_checker_that_gives_no_figure(b, reason, figure, error):
    b.item(0)
    b.p.check = Verified(None, None, reason, 0.5)
    if error:
        with pytest.raises(error):
            b.try_()
    else:
        assert b.try_() == "unverified"
    log = b.log("sentinel.check")
    assert b.p.asked == 0 and b.store.get("benchmark", "bm_0")["state"] == "active" and [(x["detail"]["figure"], x["detail"]["result"], x["cost"]) for x in log] == ([(figure, "unverified", 0.5)] if figure else [])


# ---- cases the Auditor plants ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("value, shown", [(100.0, "127.0"), (1000.0, "1,270"), (-100.0, "-127.0"), (787.0, "999.5"), (800.0, "1,016")])
def test_a_planted_case_is_known_to_be_wrong(b, value, shown):
    b.item(0, verified_value=0), b.item(1, verified_value=value, last_verified=util.ago(days=1)), b.item(2, verified_value=5.0, last_verified=util.ago(days=2))
    c = b.store.get("cases", auditor.plant(b.store, b.cfg))
    t, s = b.store.get("turns", c["turn_id"]), b.store.get("signals", c["turn_id"])
    assert c["planted"] and c["pattern_key"] == "k1" and c["trigger"] == "planted" and t["answer"] == f"The figure was {shown}." and s["thumb"] == "down" and t["cited_assets"] == ["a.b"]
    assert b.store.get("cases", auditor.plant(b.store, b.cfg))["pattern_key"] == "k2" and auditor.plant(b.store, b.cfg) is None


# ---- and the verdicts it draws -----------------------------------------------------------------------------------------------------------------
def unread(b, n, sure=0.9, **kw):
    """Closed cases whose verdict nobody read."""
    out = []
    for _ in range(n):
        c = b.add("cases", **{"state": "learn", "planted": False, "closed_at": util.iso(), **{k: v for k, v in kw.items() if k in ("state", "planted", "closed_at")}})
        out.append(b.verdict(c, **{"confidence": sure, "skipped_review": True, **{k: v for k, v in kw.items() if k not in ("state", "planted", "closed_at")}}))
    return out


@pytest.mark.parametrize("near, clear, want", [(0, 0, (0, 0)), (1, 0, (1, 0)), (0, 2, (0, 2)), (1, 9, (1, 2)), (9, 1, (2, 1)), (2, 2, (2, 1)), (20, 20, (2, 2)), (50, 50, (5, 5)), (51, 50, (6, 5)), (0, 60, (0, 6)), (2, 98, (2, 8)), (100, 1, (10, 1))])
def test_how_many_are_drawn(b, near, clear, want):
    """A tenth and at least three, half of them from the verdicts that only just skipped review."""
    unread(b, near, 0.79), unread(b, clear, 0.80 + 1e-6)
    picked = auditor.sample(b.store, b.cfg, rng=random.Random(1))
    rows = b.store.select("audit_samples")
    got = tuple(sum(r["stratum"] == s for r in rows) for s in ("near", "clear"))
    assert got == want and len(picked) == len(set(picked)) == sum(want) and all(r["probability"] == pytest.approx(got[r["stratum"] == "clear"] / (near, clear)[r["stratum"] == "clear"]) and r["outcome"] is None and r["drawn_at"] == util.iso() for r in rows) and sorted(setting(b.store, "audit.queue")) == sorted(picked)
    assert auditor.sample(b.store, b.cfg) == [] and len(setting(b.store, "audit.queue")) == sum(want), "a case has one draw"


def test_what_is_never_drawn(b):
    unread(b, 1, planted=True), unread(b, 1, state="close"), unread(b, 1, skipped_review=False), unread(b, 1, reviewer="ann"), unread(b, 1, superseded=True), unread(b, 1, state="review")
    b.store.update("cases", {"state": "close"}, {"closed_at": util.ago(days=3)})
    assert auditor.sample(b.store, b.cfg) == [] and setting(b.store, "audit.until") == util.iso()


def test_a_case_still_being_closed_waits_for_the_next_draw(b):
    """And everything closed after it waits too, or it would never have had a chance."""
    first = unread(b, 1)[0]
    b.later(minutes=1)
    stuck = b.add("cases", state="close", closed_at=util.iso(), planted=False)
    b.later(minutes=1)
    later = unread(b, 1)[0]
    assert auditor.sample(b.store, b.cfg) == [first["case_id"]] and setting(b.store, "audit.until") == stuck["closed_at"]
    b.store.update("cases", {"case_id": stuck["case_id"]}, {"state": "review"})
    assert auditor.sample(b.store, b.cfg) == [later["case_id"]]


def drawn(b, outcomes, p=0.5, days=0):
    for k, o in enumerate(outcomes):
        v, = unread(b, 1, **({"review_outcome": o, "reviewed_at": util.iso(), "reviewer": "ann"} if o else {}))
        b.add("audit_samples", verdict_id=v["verdict_id"], case_id=v["case_id"], stratum="near", probability=p, drawn_at=util.ago(days=days))


def test_how_many_verdicts_slip_through(b):
    empty = auditor.escapes(b.store, b.cfg)
    assert (empty["sampled"], empty["decided"], empty["rate"]) == (0, 0, None)
    drawn(b, ["confirmed"] * 8 + ["overturned"] * 2 + [None] * 3 + ["closed_no_action"]), drawn(b, ["overturned"], days=91), drawn(b, ["confirmed"], days=90)
    e = auditor.escapes(b.store, b.cfg)
    assert (e["sampled"], e["decided"], e["wrong"]) == (15, 11, 2) and e["rate"] == pytest.approx(2 / 11, abs=0.01) and e["low"] < e["rate"] < e["high"] and e["needs"] == max(0, stats.needed(e["target"], 2) - 11) > 0
    loose = b.cfg.with_overrides({"thresholds": {"escape_target": 0.99}})
    assert auditor.escapes(b.store, loose)["needs"] == 0 and auditor.escapes(b.store, loose)["target"] == 0.99 and auditor.escapes(b.store, b.cfg)["target"] == b.cfg.threshold("escape_target", learning.ESCAPE_TARGET)


def test_when_a_second_look_was_decided(b):
    """What the sample says itself comes first, then the day of the review. While nobody has decided there is no day."""
    drawn(b, ["confirmed", None, "closed_no_action"])
    first, *_ = b.store.select("audit_samples")
    day = lambda: {r["sample_id"]: r["decided_at"] for r in auditor._outcomes(b.store)}  # noqa: E731
    assert sorted(filter(None, day().values())) == [util.iso()] and len(day()) == 3
    b.store.update("audit_samples", {"sample_id": first["sample_id"]}, {"outcome": "overturned", "decided_at": util.ago(days=3)})
    assert day()[first["sample_id"]] == util.ago(days=3) and next(r for r in auditor._outcomes(b.store) if r["sample_id"] == first["sample_id"])["outcome"] == "overturned"


def read_(b, n, outcome, rule="r1", days=0, **kw):
    for _ in range(n):
        b.add("verdicts", reviewer="ann", review_outcome=outcome, reviewed_at=util.ago(days=days), rule=rule, superseded=False, confidence=0.9, **kw)


def test_what_the_auditor_reports(b):
    read_(b, 2, "confirmed"), read_(b, 1, "overturned"), read_(b, 1, "overturned", "r2", days=30), read_(b, 5, "overturned", days=31), read_(b, 5, "overturned", "human_review"), read_(b, 5, "closed_no_action"), b.add("verdicts", reviewer=None, review_outcome="overturned", reviewed_at=util.iso(), rule="r1")
    for state, note in (("learn", "caught: as expected"), ("close", "caught"), ("learn", "missed"), ("learn", None), ("review", "caught")):
        b.add("cases", planted=True, state=state, note=note)
    r = auditor.report(b.store, b.cfg)
    assert (r["reviewed"], r["overturned"], r["overturn_rate"], r["by_rule"]) == (4, 2, 0.5, [{"rule": "r1", "reviewed": 3, "overturned": 1}, {"rule": "r2", "reviewed": 1, "overturned": 1}]) and r["overturn_low"] == round(stats.lower(2, 4), 3)
    assert (r["planted"], r["planted_done"], r["planted_caught"], r["planted_missed"], r["alarm"]) == (5, 4, 2, 2, False) and auditor.report(Board().store, b.cfg)["overturn_rate"] == 0


@pytest.mark.parametrize("right, wrong, alarm", [(0, 4, False), (0, 5, True), (4, 4, False), (4, 8, True), (40, 12, False)])
def test_when_too_many_verdicts_are_overturned(b, right, wrong, alarm):
    read_(b, right, "confirmed"), read_(b, wrong, "overturned")
    out = auditor.run(b.store, b.cfg)
    assert out["overturn_alarm"] is out["alarm"] is alarm and len(b.alerts("overturn_rate")) == alarm and b.log("auditor.run")[0]["detail"]["overturned"] == wrong


@pytest.mark.parametrize("right, wrong, alarm", [(0, 4, False), (0, 5, True), (30, 1, False), (10, 6, True)])
def test_when_too_many_slip_through(b, right, wrong, alarm):
    drawn(b, ["confirmed"] * right + ["overturned"] * wrong)
    b.store.update("verdicts", {"reviewer": "ann"}, {"reviewed_at": util.ago(days=40)})
    out = auditor.run(b.store, b.cfg)
    assert out["escape_alarm"] is out["alarm"] is alarm and out["overturn_alarm"] is False and len(b.alerts("overturn_rate")) == alarm and {r["outcome"] for r in b.store.select("audit_samples")} <= {"confirmed", "overturned"}


# ---- a person rules --------------------------------------------------------------------------------------------------------------------------------
@pytest.fixture()
def r(monkeypatch):
    """A case that waits for a review. What comes after the ruling is not run."""
    b = Board()
    b.ruled, b.learned = [], []
    monkeypatch.setattr("core.pipeline.carry_on", lambda store, cfg, platform, case_id: store.get("cases", case_id)["state"])
    monkeypatch.setattr(learning, "absorb", lambda store, cfg, case_id: b.learned.append(case_id))
    b.c = b.case("review", turn_id="t")
    b.v = b.verdict(b.c, sub_cause="wrong_source")
    b.say = lambda outcome="confirmed", who="ann@example.invalid", why=WHY, *a: review.review(b.store, b.cfg, None, b.c["case_id"], who, outcome, why, *a)
    b.now = lambda: b.get(b.c, "cases")
    return b


def test_confirming_a_verdict(r):
    assert r.say() == "act" and r.learned == [r.c["case_id"]] and len(r.log("verdict.confirmed")) == 1
    v = r.get(r.v, "verdicts")
    assert (v["reviewer"], v["review_outcome"], v["reviewed_at"], v["superseded"]) == ("ann@example.invalid", "confirmed", util.iso(), False) and WHY not in str(r.log("verdict.confirmed")[0]["detail"])
    with pytest.raises(ValueError):
        r.say()


@pytest.mark.parametrize("args", [("maybe",), ("confirmed", "ann", "short"), ("overturned",), ("overturned", "ann", WHY, "nonsense"), ("overturned", "ann", WHY, "ai_wrong"), ("overturned", "ann", WHY, "ai_wrong", "nonsense"), ("overturned", "ann", WHY, "ai_wrong", "wrong_source")])
def test_a_ruling_that_is_not_complete(r, args):
    with pytest.raises(ValueError):
        r.say(*args)
    assert r.now()["state"] == "review" and r.get(r.v, "verdicts")["reviewer"] is None and r.log("verdict.confirmed") == []


def test_overturning_a_verdict(r):
    key = r.c["pattern_key"] or "k"
    r.store.update("cases", {"case_id": r.c["case_id"]}, {"pattern_key": key})
    base = {"state": "active", "pattern_key": key, "verdict": "ai_wrong", "sub_cause": "wrong_source", "binding": False}
    only, shared, ruled, other, sub = (r.add("precedents", **{**base, "cases": cs, "case_count": len(cs), **kw}) for cs, kw in (([r.c["case_id"]], {}), ([r.c["case_id"], "x"], {}), ([r.c["case_id"]], {"binding": True}), (["x"], {}), ([r.c["case_id"]], {"sub_cause": "wrong_filter"})))
    assert r.say("overturned", "ann@example.invalid", WHY, "data_wrong", "wrong_source") == "act"
    now = [v for v in r.store.select("verdicts") if not v["superseded"]]
    assert [(v["verdict"], v["sub_cause"], v["rule"], v["confidence"], v["review_outcome"]) for v in now] == [("data_wrong", None, "human_review", 0.99, "confirmed")] and (r.now()["cause"], r.now()["sub_cause"], r.now()["confidence"]) == ("data_wrong", None, 0.99)
    assert [(r.get(p, "precedents")["state"], r.get(p, "precedents")["case_count"]) for p in (only, shared, ruled, other, sub)] == [("retired", 0), ("active", 1), ("active", 1), ("active", 1), ("active", 1)] and len(r.log("precedent.retired")) == len(r.log("precedent.corrected")) == 1
    d = r.log("verdict.overturned")[0]["detail"]
    assert (d["from"], d["to"]) == ("ai_wrong", "data_wrong") and r.get(r.v, "verdicts")["review_outcome"] == "overturned"


def test_another_cause_of_the_same_verdict_is_an_overturn(r):
    other = next(s for s in SUB_CAUSES if s != "wrong_source")
    r.say("overturned", "ann@example.invalid", WHY, "ai_wrong", other)
    assert (r.now()["cause"], r.now()["sub_cause"]) == ("ai_wrong", other)


def test_closing_without_action(r):
    f, notice = r.fix(r.c, "ontology_page", "drafted"), r.fix(r.c, "recall_notice", "drafted")
    assert r.say("closed_no_action") == "close" and r.get(f)["state"] not in ("drafted", "awaiting_approval") and r.get(notice)["state"] == "drafted" and r.log("verdict.confirmed")[0]["detail"]["outcome"] == "closed_no_action"


@pytest.mark.parametrize("outcome, reasons, state", [("confirmed", ["Not now."], "close"), ("confirmed", ["sent back (wrong_text): x"], "act"), ("confirmed", ["sent back (a): x", "Not now."], "close"), ("confirmed", ["withdrawn: x"], "act"), ("overturned", ["Not now."], "act")])
def test_a_ruling_on_a_case_whose_draft_was_refused(r, outcome, reasons, state):
    for why in reasons:
        r.fix(r.c, "ontology_page", "rejected", reason=why)
    assert r.say(outcome, "ann@example.invalid", WHY, *(("data_wrong",) if outcome == "overturned" else ())) == state
    again = [x for x in r.log("case.reopened")]
    assert len(again) == (state == "act" and not reasons[0].startswith("withdrawn:")) and (r.now()["reopened"] or 0) == len(again)


def test_a_ruling_cut_short_and_given_again(r, monkeypatch):
    """The first click took the verdict and then died. The same person finishes it, in other words if they like."""
    monkeypatch.setattr(review, "set_state", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        r.say()
    monkeypatch.undo()
    first = r.get(r.v, "verdicts")
    monkeypatch.setattr("core.pipeline.carry_on", lambda store, cfg, platform, case_id: store.get("cases", case_id)["state"])
    r.later()
    assert r.say("confirmed", "ann@example.invalid", "Other words this time.") == "act" and len(r.log("verdict.confirmed")) == 1 and len(r.log("verdict.reason_corrected")) == 1
    now = r.get(r.v, "verdicts")
    assert now["review_reason"] != first["review_reason"] and now["reviewed_at"] == first["reviewed_at"]


def test_of_two_reviewers_at_once_one_succeeds(r):
    review._judge(r.store, r.v, "ann", "confirmed", "note_1")
    with pytest.raises(duties.Moved, match="ann.*confirmed"):
        review._judge(r.store, r.v, "bob", "overturned", "note_2")
    assert r.get(r.v, "verdicts")["reviewer"] == "ann" and r.get(r.v, "verdicts")["review_reason"] == "note_1"


def test_the_same_words_again_are_the_same_note(r):
    note = review.privacy.staff_text(r.store, r.c["case_id"], "ann", WHY)
    current = {**r.v, "review_reason": note}
    r.store.update("verdicts", {"verdict_id": r.v["verdict_id"]}, {"review_reason": note})
    assert review._put_again(r.store, r.c["case_id"], current, "ann", WHY) == note and r.log("verdict.reason_corrected") == [] and review._put_again(r.store, r.c["case_id"], current, "ann", "Other words here.") != note


def test_a_second_look(r, monkeypatch):
    monkeypatch.setattr(learning, "propose", lambda store, cfg: None)
    r.store.update("cases", {"case_id": r.c["case_id"]}, {"state": "learn", "closed_at": util.iso()})
    s = r.add("audit_samples", case_id=r.c["case_id"], verdict_id=r.v["verdict_id"], drawn_at=util.iso(), probability=0.5, stratum="near")
    look = lambda agrees, *a: review.second_look(r.store, r.cfg, r.c["case_id"], "ann@example.invalid", agrees, WHY, *a)  # noqa: E731
    for bad in (None, "true", 1, 0):
        with pytest.raises(ValueError):
            look(bad)
    with pytest.raises(ValueError):
        review.second_look(r.store, r.cfg, "none", "ann", True, WHY)
    with pytest.raises(ValueError):
        look(False)
    assert review.sampled(r.store, r.c["case_id"]) and not review.sampled(r.store, "other")
    look(True)
    assert r.get(s, "audit_samples")["outcome"] == "agreed" and r.get(s, "audit_samples")["decided_at"] == util.iso() and not review.sampled(r.store, r.c["case_id"]) and r.now()["state"] == "learn" and r.log("verdict.second_look")[0]["detail"]["agrees"] is True
    set_setting(r.store, "audit.queue", ["other"], "x")
    assert review.sampled(r.store, "other")


@pytest.mark.parametrize("planted", [False, True])
def test_a_second_look_that_disagrees(r, monkeypatch, planted):
    monkeypatch.setattr(learning, "propose", lambda store, cfg: None)
    r.store.update("cases", {"case_id": r.c["case_id"]}, {"state": "learn", "closed_at": util.iso(), "planted": planted})
    s = r.add("audit_samples", case_id=r.c["case_id"], verdict_id=r.v["verdict_id"], drawn_at=util.iso(), probability=0.5, stratum="near")
    sent, draft, notice = r.fix(r.c, state="handed_off", handed_off_at=util.iso()), r.fix(r.c, state="awaiting_approval"), r.fix(r.c, "recall_notice", "awaiting_approval")
    review.second_look(r.store, r.cfg, r.c["case_id"], "ann@example.invalid", False, WHY, "data_wrong")
    assert r.get(s, "audit_samples")["outcome"] == "overturned" and r.now()["cause"] == "data_wrong" and r.get(sent)["state"] == "handed_off"
    if planted:
        assert r.now()["state"] == "learn" and r.get(draft)["state"] == "awaiting_approval"
    else:
        assert (r.now()["state"], r.now()["reopened"], r.now()["closed_at"], r.now()["reopened_at"]) == ("act", 1, None, util.iso()) and r.get(draft)["state"] == "rejected" and r.get(notice)["state"] == "awaiting_approval", "the answer is still wrong, so the notice stands"


def test_a_notice_goes_when_the_answer_was_right_after_all(r, monkeypatch):
    monkeypatch.setattr(learning, "propose", lambda store, cfg: None)
    r.store.update("cases", {"case_id": r.c["case_id"]}, {"state": "learn", "closed_at": util.iso()})
    notice = r.fix(r.c, "recall_notice", "awaiting_approval")
    review.second_look(r.store, r.cfg, r.c["case_id"], "ann@example.invalid", False, WHY, "belief_wrong")
    assert r.get(notice)["state"] == "rejected"
