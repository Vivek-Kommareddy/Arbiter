"""How a satisfaction score is made, and the figures the first pages and the ledger show over time. Invented data."""
import math
from datetime import timedelta

import pytest

from app.backend import views
from core import ledger, living, util
from core.config import Config
from core.platform import get_platform
from intake import signals
from tests.behaviour.desk import START, Board


@pytest.fixture()
def b():
    b = Board()
    util.set_now(START)
    return b


# ---- one answer's score --------------------------------------------------------------------------------------------------------------
score = lambda status="ok", **s: signals.satisfaction(s, status)  # noqa: E731


def test_an_answer_nobody_reacted_to_has_the_usual_score_and_a_wide_range():
    got = score()
    assert got == {"satisfaction": 0.72, "low": 0.4, "high": 1.0, "basis": ["base_rate"]}


def test_what_a_reaction_does_to_the_score():
    up, down, error = score(thumb="up"), score(thumb="down"), score("error")
    assert (up["satisfaction"], down["satisfaction"], error["satisfaction"]) == (0.981, 0.072, 0.258)
    assert up["high"] == 1.0 and down["low"] == 0.0 and down["high"] - down["satisfaction"] == pytest.approx(0.32 / math.sqrt(5), abs=0.001) and up["satisfaction"] - up["low"] == pytest.approx(0.32 / math.sqrt(5), abs=0.001)
    assert error["high"] - error["satisfaction"] == pytest.approx(0.32 / math.sqrt(3), abs=0.001)
    worse = ["rephrase", "cancel", "abandon", "stated_expectation"]
    better = ["share", "schedule", "artifact", "notification", "follow_ups"]
    for names, side in ((worse, -1), (better, 1)):
        for n in names:
            got = score(**{n: True})
            assert (got["satisfaction"] - 0.72) * side > 0 and got["basis"] == [n] and score(thumb="up", **{n: True})["basis"] == ["thumb_up", n]
    order = ["thumb_down", "error", "stated_expectation", "rephrase", "cancel", "abandon", "follow_ups", "notification", "share", "schedule", "thumb_up"]
    one = lambda n: score("error" if n == "error" else "ok", **({"thumb": n[6:]} if n.startswith("thumb") else {} if n == "error" else {n: True}))["satisfaction"]  # noqa: E731
    got = [one(n) for n in order]
    assert got == sorted(got) and len(set(got)) == len(got) and one("artifact") == one("share"), "a complaint weighs more than a guess from behaviour"
    assert got == [0.072, 0.258, 0.388, 0.436, 0.486, 0.536, 0.776, 0.838, 0.863, 0.885, 0.981]


def test_a_thumb_outweighs_two_signs_from_behaviour():
    assert score(thumb="down", share=True, schedule=True)["satisfaction"] < 0.5 < score(thumb="up", rephrase=True, abandon=True)["satisfaction"]


# ---- what a conversation says -----------------------------------------------------------------------------------------------------------
def turn(k, minutes, question="net revenue for EMEA last month", **more):
    return {"turn_id": f"t{k}", "time": util.iso(START + timedelta(minutes=minutes)), "question": question, "answer": "It was $5,000.", "status": "ok", "person_hash": "p", "tools": [], "cited_assets": ["a.b.c"], **more}


@pytest.mark.parametrize("gap,again", [(9, True), (10, True), (10.1, False), (600, False)])
def test_the_same_question_soon_after_is_asked_again(b, gap, again):
    got = signals.conversation_signals([turn(1, 0), turn(2, gap, "net revenue for EMEA in last month")], [], b.cfg)
    assert got["t1"]["rephrase"] is again and not got["t2"]["rephrase"] and got["t1"]["follow_ups"] == (0 if again else 1)


def test_how_much_an_answer_mattered(b):
    got = signals.conversation_signals([turn(1, 0), turn(2, 20, "headcount by team"), turn(3, 40, "parking spaces in Lisbon")], [util.iso(START + timedelta(minutes=20))], b.cfg)
    assert [got[f"t{k}"]["follow_ups"] for k in (1, 2, 3)] == [2, 1, 0] and [got[f"t{k}"]["share"] for k in (1, 2, 3)] == [False, True, False] and [got[f"t{k}"]["impact_tier"] for k in (1, 2, 3)] == [1, 2, 0]


# ---- the first page -----------------------------------------------------------------------------------------------------------------
def test_thirty_days_of_questions_and_eight_weeks_of_verdicts(b):
    def asked(days, score, thumb=None, **kw):
        t = b.add("turns_redacted", time=util.iso(START - timedelta(days=days, **kw)), question="q", person_hash="p")
        if score is not None:
            b.add("scores", turn_id=t["turn_id"], satisfaction=score)
        if thumb:
            b.add("signals", turn_id=t["turn_id"], thumb=thumb)
    asked(0, 0.9, "up"), asked(0, 0.5, "down"), asked(0, 0.3), asked(0, None), asked(29, 0.2, "down"), asked(30, 1.0, "up", minutes=1), asked(40, 1.0)
    for weeks, verdict in ((0, "ai_wrong"), (0, "data_wrong"), (7, "ai_wrong"), (8, "ai_wrong")):
        c = b.case(opened_at=util.iso(START - timedelta(weeks=weeks)))
        b.store.update("cases", {"case_id": c["case_id"]}, {"opened_at": util.iso(START - timedelta(weeks=weeks)), "cause": verdict}), b.verdict(c, verdict)
    out = views.overview(b.store, b.cfg, get_platform(b.cfg, b.store))
    trend = out["trend"]
    assert len(trend) == 30 and trend[-1] == {"date": "2026-11-02", "turns": trend[-1]["turns"], "satisfaction": 0.567, "down": 1, "up": 1} and trend[0]["date"] == "2026-10-04" and (trend[0]["satisfaction"], trend[0]["down"]) == (0.2, 1)
    assert [d["satisfaction"] for d in trend[1:-1]] == [None] * 28 and out["kpis"]["satisfaction"] == 0.475 and (out["kpis"]["thumbs_down"], out["kpis"]["thumbs_up"]) == (2, 1)
    mix = next(v for v in out.values() if isinstance(v, list) and v and "week" in v[0])
    assert [w["week"] for w in mix] == [(START.date() - timedelta(weeks=n)).isoformat() for n in range(7, -1, -1)] and (mix[0]["ai_wrong"], mix[-1]["ai_wrong"], mix[-1]["data_wrong"], sum(w["ai_wrong"] for w in mix)) == (1, 1, 1, 2)


# ---- what it was worth ------------------------------------------------------------------------------------------------------------------
def test_what_arbiter_did_in_thirty_days(b):
    for k, (days, s) in enumerate(((1, 0.7), (1, 0.69), (29, 0.9), (31, 0.9))):
        b.add("turns_redacted", turn_id=f"t{k}", time=util.ago(days=days), question="q"), b.add("scores", turn_id=f"t{k}", satisfaction=s)
        b.add("signals", turn_id=f"t{k}", thumb="up", impact_tier=k)
    b.add("activity_log", action="x", actor="a", cost=0.12345, time=util.ago(days=1)), b.add("activity_log", action="x", actor="a", cost=9.0, time=util.ago(days=31))
    got = living.value(b.store, b.cfg)
    assert (got["days"], got["turns"], got["trusted_answers"], got["spend"], got["cost_per_trusted_answer"], got["valued_answers"]) == (30, 3, 2, 0.12, 0.0617, 1)
    assert living.value(Board().store, b.cfg)["cost_per_trusted_answer"] is None


def test_what_is_likely_to_fail_next(b):
    def trust(asset, domain, trend, level):
        b.add("asset_trust", asset=asset, domain=domain, trend=trend, trust=level, computed_at=util.iso())
    trust("a1", "falling", -0.2, 0.5), trust("a2", "falling", -0.1, 0.7), trust("b1", "steady", 0.0, 0.95), trust("c1", "planned", 0.1, 0.9)
    b.store.update_setting("planned_changes", lambda _: [{"asset": "c1"}, {"asset": "c1"}], "x") if hasattr(b.store, "update_setting") else None
    class Quiet:  # noqa: E306
        def changes(self, since):
            assert since == util.ago(days=7)
            return [{"asset": "a1", "change_type": "schema"}, {"asset": "a1", "change_type": "data_update"}, {"asset": "zz", "change_type": "schema"}]
    got = {d["domain"]: d for d in living.forecast(b.store, b.cfg, Quiet())}
    assert list(got) == ["falling", "planned", "steady"] and [d["level"] for d in got.values()] == ["high", "medium", "low"]
    assert (got["falling"]["trend"], got["falling"]["trust"], got["falling"]["recent_changes"], got["planned"]["planned_changes"]) == (-0.15, 0.6, 1, 2)
    assert got["falling"]["risk"] > got["planned"]["risk"] > got["steady"]["risk"] > 0 and max(d["risk"] for d in got.values()) <= 1


# ---- the ledger ---------------------------------------------------------------------------------------------------------------------
def test_demand_and_trust_by_area(b):
    for k in range(10):
        b.add("turns_redacted", turn_id=f"t{k}", time=util.ago(days=k), domain="finance", person_hash=f"p{k % 5}", status="ok" if k else "error", cited_assets=["a"] if k > 1 else [])
        if k < 8:
            b.add("scores", turn_id=f"t{k}", satisfaction=1.0 if k % 4 else 0.0)
    for k in range(9):
        b.add("turns_redacted", time=util.ago(days=1), domain="small", person_hash=f"q{k % 4}", status="ok", cited_assets=["a"])
    b.add("turns_redacted", time=util.ago(days=31), domain="finance", person_hash="p9", status="ok", cited_assets=["a"])
    b.case("act"), b.case("close"), b.case("learn")
    got = ledger.demand_map(b.store, b.cfg)
    assert got == [{"domain": "finance", "demand": 10, "trust": 0.75, "low": 0.499, "high": 1, "unanswered": 2, "people": 5, "open_cases": 1}]


def test_an_asset_with_few_answers_is_trusted_as_its_area(b):
    rows = [{"domain": "d", "satisfaction": s, "assets": a, "failed": s < 0.5} for s, a in [(1.0, ["good"])] * 40 + [(0.0, ["good", "bad"])] * 4 + [(1.0, ["new"])]]
    got = ledger._trust(rows)
    assert got["good"]["trust"] > got["new"]["trust"] > got["bad"]["trust"] and (got["good"]["volume"], got["bad"]["volume"], got["new"]["volume"]) == (44, 4, 1)
    for g in got.values():
        assert 0 <= g["low"] <= g["trust"] <= g["high"] <= 1 and g["trust"] == round(g["trust"], 3)
    assert got["new"]["high"] - got["new"]["low"] > 2 * (got["good"]["high"] - got["good"]["low"])


# ---- the hourly look at itself ---------------------------------------------------------------------------------------------------------
def test_intake_is_fresh_for_a_day_and_a_little(b):
    look = lambda: living.pulse(b.store, b.cfg, get_platform(b.cfg, b.store))["checks"]["intake.fresh"]  # noqa: E731
    assert look() == {"ok": False, "detail": "never run", "critical": False}
    b.add("activity_log", action="intake.run", actor="intake", subject="", detail={}, time=util.iso())
    b.later(hours=25, minutes=30)
    assert look() == {"ok": True, "detail": "last run 25.5 hours ago", "critical": False}
    b.later(minutes=30)
    assert look()["ok"] is False
