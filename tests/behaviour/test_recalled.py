"""Which past answers are taken back with a verdict, and who is told."""
from datetime import timedelta

import pytest

from core import recalls, util
from core.platform import Health, HistoryEvent, Platform, Verified
from tests.behaviour.desk import Board

ASKS = "What was net revenue for EMEA last month?"
TABLE = "main.a.b"


class World:
    """A case whose verdict is in force, and answers other people were given."""
    def __init__(self, cause="ai_wrong", **finding):
        self.b = b = Board()
        self.case = b.case("close", cause=cause)
        b.verdict(self.case, cause)
        self.turn("own", "$5", time=util.iso(), turn_id=self.case["turn_id"], cited=[TABLE])
        self.right, self.checked, self.events, self.health = 7.0, [], [], {}
        self.platform = p = Platform(b.cfg, b.store)
        p.verify = lambda q, at=None, want=None: self.checked.append((q, at[:10])) or (self.right if isinstance(self.right, Verified) else Verified(self.right, cost=0.1))
        p.history = lambda asset, days=90: self.events
        p.asset_health = lambda asset, at=None: self.health.get(at, Health(known=True, fresh=False))
        if finding:
            self.finds("source_unhealthy", {"asset": TABLE, **finding})

    def finds(self, claim, value):
        self.b.add("findings", case_id=self.case["case_id"], claim=claim, value=value)
        return self

    def turn(self, who, answer, tier=3, thumb=None, time=None, turn_id=None, key="revenue", question=ASKS, cited=(), hours=1):
        turn_id = turn_id or f"turn_{who}"
        self.b.add("turns", turn_id=turn_id, person_hash=who, conversation_id=who, question=question, answer=answer, pattern_key=key, cited_assets=list(cited), time=time or util.iso(util.now() - timedelta(hours=hours)))
        self.b.add("signals", turn_id=turn_id, impact_tier=tier, thumb=thumb)
        return turn_id

    def sweep(self):
        return {r["person_hash"]: r for r in recalls.sweep(self.b.store, self.b.cfg, self.platform, self.b.get(self.case, "cases"))}


def test_a_wrong_answer_nobody_complained_of_is_taken_back():
    w = World()
    w.turn("ann", "Net revenue was $5."), w.turn("bob", "Net revenue was $7."), w.turn("cat", "I do not know."), w.turn("dan", "$5", tier=1), w.turn("eve", "$5", thumb="down"), w.turn("fay", "$5", tier=2), w.turn("gus", "$5", key="other"), w.turn("me", "$5", turn_id="sentinel_1"), w.turn("none", None), w.turn("ups", "$5", thumb="up")
    got = w.sweep()
    assert {p: (r["state"], r["wrong_value"], r["corrected_value"], r["reason"], r["impact_tier"]) for p, r in got.items()} == {p: (s, 5.0, 7.0, "corrected", t) for p, s, t in (("ann", "awaiting_signoff", 3), ("dan", "corrected", 1), ("fay", "awaiting_signoff", 2), ("ups", "awaiting_signoff", 3))}
    notices = w.b.store.select("fixes", {"type": "recall_notice"})
    assert {f["undo"]["recall_id"] for f in notices} == {r["recall_id"] for r in got.values() if r["state"] == "awaiting_signoff"} and {f["state"] for f in notices} == {"awaiting_approval"} and len(w.checked) == 1, "the same question on the same day is checked once"
    entry, = w.b.log("recall.sweep")
    assert entry["detail"] == {"found": 4, "to_notify": 3, "checked": [recalls._mark("revenue")]} and entry["cost"] == 0.1 and len(recalls._mark("revenue")) == 12 and w.sweep() == {} and len(w.b.store.select("recalls")) == 4


def test_the_whole_region_is_looked_at_and_each_day_has_its_figure():
    w = World().finds("failure_region", {"failing_keys": ["margin"]})
    w.turn("ann", "$5", key="margin"), w.turn("bob", "$5", hours=30), w.turn("cat", "$5", hours=31, question="What was the margin for EMEA last month?")
    assert set(w.sweep()) == {"ann", "bob", "cat"} and len(w.checked) == 3 and w.b.log("recall.sweep")[0]["detail"]["checked"] == sorted(map(recalls._mark, ("margin", "revenue")))


@pytest.mark.parametrize("v, taken", [(Verified(None, reason="no_route"), False), (Verified(5.05), False), (Verified(5.2), True), (Verified(5.0e6), False), (Verified(7.0, segment="APAC"), True)])
def test_only_a_figure_that_was_shown_to_be_wrong(v, taken):
    w = World()
    w.right = v
    w.turn("ann", "Net revenue was $5.")
    assert bool(w.sweep()) is taken


def test_another_segment_was_measured():
    from core.platform import Asked
    w = World()
    w.right = Verified(7.0, segment="APAC")
    w.platform.resolve = lambda turns: Asked(ASKS, segment="EMEA")
    w.turn("ann", "Net revenue was $5.")
    assert w.sweep() == {}


def test_what_was_checked_is_not_paid_for_again():
    w = World()
    w.turn("ann", "$7")
    assert w.sweep() == {} and len(w.checked) == 1
    w.b.later(hours=8)
    w.turn("bob", "$5", hours=1), w.turn("old", "$5", hours=15), w.turn("near", "$5", hours=10)
    assert set(w.sweep()) == {"bob", "near"}, "answers from just before the last sweep may have arrived after it"
    assert w.b.log("recall.sweep")[-1]["detail"]["checked"] == [recalls._mark("revenue")]
    w.finds("failure_region", {"failing_keys": ["margin"]}).b.later(hours=9)
    w.turn("cat", "$5", key="margin", hours=48)
    assert set(w.sweep()) == {"cat"} and len(w.b.log("recall.sweep")[-1]["detail"]["checked"]) == 2


@pytest.mark.parametrize("state, corrected, told", [("notified", 7.0, False), ("notified", 9.0, False), ("notified", None, True), ("withdrawn", 7.0, True)])
def test_nobody_is_told_twice(state, corrected, told):
    w = World()
    t = w.turn("ann", "$5")
    w.b.add("recalls", case_id="another", turn_id=t, person_hash="ann", state=state, corrected_value=corrected)
    assert bool(w.sweep()) is told


def test_a_recall_taken_back_with_its_verdict_comes_again_with_it():
    w = World()
    w.turn("ann", "$5")
    first = w.sweep()["ann"]
    w.b.store.update("recalls", {}, {"state": "withdrawn"})
    w.b.later(hours=10)
    assert w.sweep()["ann"]["recall_id"] != first["recall_id"]


def test_a_notice_lost_half_way_is_written_by_the_next_sweep():
    w = World()
    t = w.turn("ann", "$5")
    r = w.b.add("recalls", case_id=w.case["case_id"], turn_id=t, person_hash="ann", state="awaiting_signoff", corrected_value=7.0, wrong_value=5.0, impact_tier=3)
    for _ in range(2):
        assert w.sweep() == {}
        notice, = w.b.store.select("fixes", {"type": "recall_notice"})
        assert notice["undo"] == {"recall_id": r["recall_id"]} and notice["state"] == "awaiting_approval"


# ---- a source that was unsound --------------------------------------------------------------------------------------------
def test_answers_on_an_unsound_table_are_taken_back_without_a_figure():
    w = World("data_wrong", check="quality", age_hours=10)
    for who, hours, cited in (("early", 11, [TABLE]), ("first", 10, [TABLE]), ("mid", 5, ["x", TABLE]), ("other", 5, ["main.x.y"]), ("none", 5, [])):
        w.turn(who, "$5", hours=hours, cited=cited)
    w.turn("me", "$5", turn_id="sentinel_1", cited=[TABLE])
    got = w.sweep()
    assert {p: (r["wrong_value"], r["corrected_value"], r["reason"]) for p, r in got.items()} == {p: (5.0, None, "unknown") for p in ("first", "mid")} and w.checked == [] and w.sweep() == {}


@pytest.mark.parametrize("material, taken", [("no", False), ("yes", True), (None, True)])
def test_a_fault_that_moved_nothing_takes_nothing_back(material, taken):
    w = World("data_wrong", check="quality", age_hours=10, material=material, cited="main.v.w")
    w.turn("ann", "$5", cited=["main.v.w"])
    assert bool(w.sweep()) is taken


def test_a_late_table_was_sound_until_it_was_late():
    w = World("data_wrong", check="freshness", age_hours=50)
    allowed = 24 * w.b.cfg.threshold("freshness_grace", 1.5)        # the table is expected once a day
    for who, hours in (("before", 50 - allowed + 0.5), ("after", 50 - allowed - 0.5), ("fresh", 2)):
        w.turn(who, "$5", hours=hours, cited=[TABLE])
    w.health[util.iso(util.now() - timedelta(hours=2))] = Health(known=True, fresh=True)
    got = w.sweep()
    assert {p: r["reason"] for p, r in got.items()} == {"after": "source_was_stale"}
    day = World("data_wrong", check="freshness", age_hours=5)
    day.turn("ann", "$5", cited=[TABLE], hours=0)
    assert recalls._unsound(day.b.cfg, day.platform, {"time": util.iso()}, {"asset": TABLE, "check": "freshness", "age_hours": 5})[0] == util.iso(), "never later than the answer itself"


@pytest.mark.parametrize("event, age, fresh, ends", [(("data_load", 5), 0, None, True), (("data_load", None), 0, None, True), (("data_load", 0), 0, None, False), (("delete", 5), 0, None, False), (("data_load", 5), 3, None, False), (("data_load", 5), None, None, True), (("data_load", 5), None, False, False), (("unknown", None), 3, False, True)])
def test_when_a_table_was_sound_again(event, age, fresh, ends):
    w = World("data_wrong")
    at = lambda h: util.iso(util.now() + timedelta(hours=h))  # noqa: E731
    w.events = [HistoryEvent(at(-1), "data_load", 5), HistoryEvent(at(0), "data_load", 5), HistoryEvent(at(2), *event)]
    w.health = {at(h): Health(known=True, fresh=fresh, age_hours=age) for h in (0, 2)}
    origin = {"time": util.iso()}
    w.b.later(hours=5)
    since, until = recalls._unsound(w.b.cfg, w.platform, origin, {"asset": TABLE, "check": "quality", "age_hours": None})
    assert since == origin["time"] and until == (at(-3) if ends else util.iso())


def test_an_answer_given_when_the_table_was_sound_again_stays():
    w = World("data_wrong", check="quality", age_hours=10)
    w.b.later(hours=6)
    w.events = [HistoryEvent(util.iso(util.now() - timedelta(hours=3)), "unknown")]
    for who, hours in (("before", 4), ("at", 3), ("after", 2)):
        w.turn(who, "$5", hours=hours, cited=[TABLE])
    assert set(w.sweep()) == {"before"}


def test_other_verdicts_and_missing_questions_take_nothing_back():
    w = World("belief_wrong")
    w.turn("ann", "$5")
    assert w.sweep() == {} and w.b.log("recall.sweep")[0]["detail"] == {"found": 0, "to_notify": 0, "checked": []}
    w = World("data_wrong", check="quality", age_hours=10)
    w.turn("ann", "$5", cited=[TABLE])
    w.b.store.delete("turns", {"turn_id": w.case["turn_id"]})
    assert w.sweep() == {}


def test_only_the_person_told_can_acknowledge():
    w = World()
    r = w.b.add("recalls", case_id="c", turn_id="t", person_hash="ann", state="notified")["recall_id"]
    for who, rid in (("bob", r), ("ann", "none")):
        with pytest.raises(ValueError, match="not addressed to you"):
            recalls.acknowledge(w.b.store, rid, who)
    got = recalls.acknowledge(w.b.store, r, "ann")
    assert got["state"] == "acknowledged" and got["acknowledged_at"] == util.iso() and len(w.b.log("recall.acknowledged", r)) == 1
    with pytest.raises(ValueError, match="not been sent"):
        recalls.acknowledge(w.b.store, r, "ann")
