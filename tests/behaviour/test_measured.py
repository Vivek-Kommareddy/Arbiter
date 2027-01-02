"""What a proof asks and concludes, and what the watch after a fix counts."""
import random
from datetime import timedelta

import pytest

from agents.base import Ctx
from core import controls, effect, fixes, privacy, util
from core.platform import LostLease, Platform, Verified
from core.store import StoreUnavailable
from tests.behaviour.desk import START, Board

OWN = "What was net revenue for EMEA last month?"


# ---- the proof ------------------------------------------------------------------------------------------------------
class Lab:
    """A case with a fix, and runs that answer as scripted: `say(question, with_fix, set number)` gives the votes."""
    def __init__(self, monkeypatch, say, sub_cause="wrong_source", thumb=None, **cfg):
        self.b = Board(reruns=True)
        self.case = self.b.case("prove", assets=["main.a.b"], question=OWN)
        self.b.add("turns", turn_id=self.case["turn_id"], question=OWN, answer="$5", time=util.iso(), status=thumb or "ok")
        self.fix = self.b.fix(self.case, state="drafted", proof=None, patch="p")
        self.verdict, self.asked, self.checked, self.say = {"sub_cause": sub_cause}, [], [], say

        def rerun(ctx, question, expected, purpose, **kw):
            side = kw["phase"] == "after"
            assert (kw.get("candidate_fix") or {}).get("draft") == (self.fix["draft"] if side else None) and kw["fix_id"] == self.fix["fix_id"]
            n = sum(a[0] == question and a[1] == side and a[2] == purpose for a in self.asked)
            self.asked.append((question, side, purpose, expected, kw["accept_clarification"]))
            votes = say(question, side, n)
            return {"votes": votes, "judge": max(votes, key=votes.get), "cost": 0.5}
        monkeypatch.setattr(fixes, "rerun", rerun)
        platform = Platform(self.b.cfg, self.b.store)
        platform.verify = lambda q, at=None, want=None: self.checked.append((q, bool(want))) or Verified(7.0, cost=0.25)
        self.ctx = Ctx(self.b.store, self.b.cfg, platform, self.case)

    def bench(self, *items):
        for n, (question, assets) in enumerate(items):
            self.b.add("benchmark", benchmark_id=f"bm{n:02}", question=question, pattern_key=f"b{n}", verified_value=float(n), assets=assets, state="active")
        return self

    def run(self):
        self.proof = fixes.prove(self.ctx, self.fix, self.verdict)
        return self.proof

    def sets(self, question, side=None, purpose=None):
        return sum(a[0] == question and side in (None, a[1]) and purpose in (None, a[2]) for a in self.asked)


P, F, U = {"pass": 3}, {"fail": 3}, {"unknown": 3}
mends = lambda q, side, n: P if side or q != OWN else F  # noqa: E731


def test_a_fix_that_mends_its_question_and_harms_nothing(monkeypatch):
    lab = Lab(monkeypatch, mends).bench(("one", ["main.a.b"]), ("two", []))
    p = lab.run()
    row, entry = lab.b.get(lab.fix), lab.b.log("fix.proved")[0]
    assert (p["status"], p["reason"], p["improved"], row["state"], row["proof"]["status"]) == ("passed", None, True, "drafted", "passed")
    n = lab.sets(OWN, True)
    assert n == lab.sets(OWN, False) and p["failing"] == {**p["failing"], "total": 1, "before_pass": 0, "after_pass": 1, "looks": n, "unread": 0, "runs": {"before": [0, 3 * n], "after": [3 * n, 3 * n]}} and p["failing"]["gain"] == 1.0
    assert p["benchmark"] == {"total": 2, "near": 1, "before_pass": None, "after_pass": 2, "regressions": 0, "unclear": 0, "asked_again": 0, "worse_overall": False, "sets": 4, "unsettled": 0}
    assert p["cost"] == 0.25 + 0.5 * (2 * n + 4) == entry["cost"] and lab.checked == [(OWN, True)] and [a[3] for a in lab.asked if a[0] == "two"] == [1.0, 1.0] and {a[3] for a in lab.asked if a[0] == OWN} == {7.0} and lab.sets("one", False) == 0
    assert p["questions"] == [{"key": "revenue", "set": "failing", "before": "fail", "after": "pass"}] + [{"key": f"b{i}", "set": "benchmark", "before": None, "after": "pass", "near": i == 0, "checked": "same"} for i in (0, 1)]
    assert "19 times in 20" in p["caution"] and "No question in it" not in p["caution"] and p["identity"] == lab.b.cfg.get("identities.hunter") and entry["detail"]["failing"] == p["failing"]


@pytest.mark.parametrize("say, status, reason, looks", [
    (lambda q, s, n: P, "inconclusive", "did not fail when they were asked again", 1),
    (lambda q, s, n: U, "inconclusive", "no answer could be compared", 1),
    (lambda q, s, n: F, "failed", "cannot be removing even half", None),
    (lambda q, s, n: {"pass": 2, "fail": 1} if s else {"pass": 1, "fail": 2}, "inconclusive", "more runs would settle it", 3),
    (lambda q, s, n: {"pass": 2, "fail": 1}, "inconclusive", "would not change that", 3)])
def test_a_proof_that_does_not_pass(monkeypatch, say, status, reason, looks):
    lab = Lab(monkeypatch, say).bench(("one", []))
    p = lab.run()
    assert p["status"] == status and reason in p["reason"] and p["benchmark"] is None and not p["improved"] and lab.sets("one") == 0 and lab.b.get(lab.fix)["state"] == "drafted" and "not looked for" in p["caution"]
    assert looks in (None, p["failing"]["looks"]) and lab.sets(OWN) == 2 * p["failing"]["looks"] and p["failing"]["unread"] == (say(OWN, 0, 0) == U)


def test_the_failing_questions_that_were_found_are_asked_as_well(monkeypatch):
    lab = Lab(monkeypatch, lambda q, side, n: P if side or q == "q9" else F)
    for n in range(9):
        lab.b.add("reruns", case_id=lab.case["case_id"], purpose="hunt", judge="fail", pattern_key=f"k{n % 8}", question=f"q{n}")
    lab.b.add("reruns", case_id=lab.case["case_id"], purpose="hunt", judge="fail", pattern_key="revenue", question="own again")
    lab.b.add("reruns", case_id=lab.case["case_id"], purpose="hunt", judge="pass", pattern_key="ok", question="fine")
    lab.b.add("reruns", case_id="other", purpose="hunt", judge="fail", pattern_key="o", question="theirs")
    p = lab.run()
    assert {a[0] for a in lab.asked} == {OWN, *(f"q{n}" for n in range(7))} and p["failing"]["total"] == 8 and p["failing"]["looks"] == 1 and [c for c in lab.checked if c[1]] == [(OWN, True)] and len(lab.checked) == 8
    assert p["status"] == "inconclusive" and "no benchmark question could be asked" in p["reason"] and p["benchmark"]["total"] == 0 and p["improved"] is True and p["questions"][1]["key"] == privacy.key("q0")


def test_an_answer_that_asks_back_counts_only_where_it_should_have_asked(monkeypatch):
    for sub, clarify in (("should_have_asked", True), ("wrong_source", False)):
        lab = Lab(monkeypatch, mends, sub).bench(("one", []))
        lab.run()
        assert {a[4] for a in lab.asked if a[0] == OWN} == {clarify} and {a[4] for a in lab.asked if a[0] == "one"} == {False}


def test_a_question_that_broke_stops_the_fix(monkeypatch):
    lab = Lab(monkeypatch, lambda q, side, n: (F if side else P) if q == "one" else mends(q, side, n)).bench(("one", []), ("two", []))
    p = lab.run()
    b = p["benchmark"]
    assert p["status"] == "failed" and "got worse" in p["reason"] and p["improved"] and b["regressions"] == 1 and b["asked_again"] == 1 and b["after_pass"] == 1 and lab.sets("one", True, "benchmark") == lab.sets("one", False, "benchmark") + 1 and lab.sets("two") == 2 and b["sets"] == lab.sets("one") + 2
    row = next(r for r in p["questions"] if r["key"] == "b0")
    assert (row["before"], row["after"], row["checked"]) == ("pass", "fail", "worse") and "No question in it uses a source" in p["caution"]


def test_one_slip_is_asked_again_and_cleared(monkeypatch):
    lab = Lab(monkeypatch, lambda q, side, n: {"pass": 2, "fail": 1} if q == "one" and side and n == 0 else mends(q, side, n)).bench(("one", ["main.a.b"]))
    p = lab.run()
    b = p["benchmark"]
    assert p["status"] == "passed" and b["asked_again"] == 1 and b["regressions"] == b["unclear"] == b["unsettled"] == 0 and b["before_pass"] == 1 == b["near"]
    first, before, after = (2, 3), (3 * lab.sets("one", False), 3 * lab.sets("one", False)), (3 * (lab.sets("one", True) - 1),) * 2
    assert effect.halved(first, before, after) >= fixes.SURE and effect.halved(first, (before[0] - 3,) * 2, (after[0] - 3,) * 2) < fixes.SURE, "asked until it is settled and not longer"


def test_what_fails_either_way_gets_few_runs(monkeypatch):
    lab = Lab(monkeypatch, lambda q, side, n: F if q == "one" else mends(q, side, n)).bench(("one", []))
    p = lab.run()
    assert p["status"] == "passed" and p["benchmark"]["asked_again"] == 1 and p["benchmark"]["unsettled"] == 0 and 3 * lab.sets("one", False) == fixes.BROKEN_AFTER and p["benchmark"]["before_pass"] == 0


def test_an_answer_that_varies_is_asked_until_the_runs_are_used_up(monkeypatch):
    wobbly = lambda q, side, n: {"pass": 2, "fail": 1} if q != OWN else mends(q, side, n)  # noqa: E731
    lab = Lab(monkeypatch, wobbly).bench(*((f"q{i}", []) for i in range(14)))
    p = lab.run()
    b = p["benchmark"]
    assert b["total"] == fixes.BENCH_ITEMS == b["asked_again"] and b["sets"] in (fixes.MOST_SETS, fixes.MOST_SETS - 1) and b["unsettled"] > 0 and f"{b['unsettled']} of the 12 benchmark questions do not" in p["caution"] and p["status"] == "passed"
    alone = Lab(monkeypatch, wobbly).bench(("q0", []))
    alone.run()
    assert alone.sets("q0", False) * 3 <= fixes.MOST_RUNS and alone.proof["benchmark"]["unsettled"] == 0


def test_questions_near_the_fix_are_asked_first(monkeypatch):
    lab = Lab(monkeypatch, mends).bench(("about bookings", []), ("What was net revenue for EMEA this month?", []), ("far", ["main.x.y", "main.a.b"]), *((f"z{i}", []) for i in range(11)))
    lab.run()
    order = list(dict.fromkeys(a[0] for a in lab.asked if a[2] == "benchmark"))
    assert order[:3] == ["far", "What was net revenue for EMEA this month?", "about bookings"] and len(order) == 12


def test_a_stop_in_the_middle_leaves_it_open(monkeypatch):
    for when, words in (("prove", "stopped before the answer was clear: budget"), ("benchmark", "the benchmark was cut short: budget. 2 of 3 questions still have to be asked")):
        lab = Lab(monkeypatch, mends if when == "benchmark" else lambda q, s, n: {"pass": 2, "fail": 1} if s else {"pass": 1, "fail": 2}).bench(("one", []), ("two", []), ("three", []))
        monkeypatch.setattr(controls, "reruns_allowed", lambda store, cfg, lab=lab, when=when: "budget" if sum(a[2] == when for a in lab.asked) >= 2 else None)
        p = lab.run()
        assert p["status"] == "inconclusive" and words in p["reason"] and lab.b.get(lab.fix)["state"] == "drafted"
        assert p["failing"]["looks"] == 1 if when == "prove" else p["benchmark"]["total"] == 1


def test_a_proof_that_may_not_run_or_breaks(monkeypatch):
    lab = Lab(monkeypatch, mends)
    controls.set_stop(lab.b.store, True, "ann", "wait for me")
    assert lab.run() == {"status": "skipped", "reason": "stopped"} == lab.b.get(lab.fix)["proof"] and lab.b.get(lab.fix)["state"] == "drafted" and lab.asked == []
    controls.set_stop(lab.b.store, False, "ann", "go on then")
    for error, state in ((KeyError, "drafted"), (LostLease, "proving"), (StoreUnavailable, "proving")):
        monkeypatch.setattr(fixes, "rerun", lambda *a, e=error, **k: (_ for _ in ()).throw(e("x")))
        with pytest.raises(error):
            lab.run()
        assert lab.b.get(lab.fix)["state"] == state


def test_a_fix_that_moved_on_keeps_what_it_has(monkeypatch):
    lab = Lab(monkeypatch, lambda q, side, n: lab.b.store.update("fixes", {}, {"state": "rejected"}) and mends(q, side, n))
    lab.run()
    assert lab.b.get(lab.fix)["state"] == "rejected" and lab.b.get(lab.fix)["proof"] is None and lab.b.log("fix.proved") == []


def test_what_the_approver_is_told_the_benchmark_could_miss():
    say = lambda total, unsettled: fixes._limits({"total": total, "unsettled": unsettled})  # noqa: E731
    assert "not looked for" in fixes._limits(None) == say(0, 0) and "1 of the 5 benchmark questions does not" in say(5, 1) and "it was settled: it can" in say(5, 1) and "2 of the 5 benchmark questions do not" in say(5, 2) and "they were settled: one of them can" in say(5, 2)


# ---- the watch --------------------------------------------------------------------------------------------------------
GOOD, BAD = ["thumb_up"], ["thumb_down"]


class Watched:
    """A fix sent ten days after the board's first day and watched for ten; `talk` adds questions with reactions."""
    def __init__(self, **fix):
        b = self.b = Board()
        self.sent = START + timedelta(days=10)
        self.case = b.case("learn", pattern_key="revenue", opened_at=util.iso(START))
        b.store.update("turns_redacted", {}, {"time": util.iso(START - timedelta(days=5)), "domain": "finance"})
        b.add("findings", case_id=self.case["case_id"], claim="failure_region", value={"failing_keys": ["revenue", "margin", None]})
        self.fix = b.fix(self.case, state="watching", handed_off_at=util.iso(self.sent), watch_until=util.iso(self.sent + timedelta(days=10)), **{"mode": "manual", **fix})
        util.set_now(self.sent + timedelta(days=10))
        self.n = 0

    def talk(self, days, n, failed, key="revenue", domain="finance", who=None, silent=0):
        """`n` people react within one day, `failed` of them badly, `days` after the fix was sent."""
        for i in range(n + silent):
            self.n += 1
            t = self.b.add("turns_redacted", turn_id=f"t{self.n}", time=util.iso(self.sent + timedelta(days=days, minutes=self.n % 900)), pattern_key=key, domain=domain, person_hash=who or f"p{self.n}", question="q")
            if i < n:
                self.b.add("scores", turn_id=t["turn_id"], basis=BAD if i < failed else GOOD)
        return self

    def around(self, before, after, **kw):
        return self.talk(-3, *before, **kw).talk(3, *after, **kw)

    def watch(self):
        out = fixes.watch(self.b.store, self.b.cfg, None)
        return out[0] if out else None


def test_a_fix_that_helped_is_confirmed():
    w = Watched().around((60, 55), (60, 5)).around((60, 20), (60, 20), key="other")
    r = w.watch()
    f = w.b.get(w.fix)
    assert r["helped"] is True and r["final"] and r["look"] == 1 and (r["before"], r["after"], r["turns_before"], r["turns_after"], r["silent_after"]) == (0.917, 0.083, 60, 60, 0) and (r["control_before"], r["control_after"], r["compared_with"], r["other_fixes"]) == (0.333, 0.333, "subject area", 0) and r["note"].startswith("fewer failures")
    assert f["state"] == "confirmed" and f["watch_result"]["helped"] is True and w.b.get(w.case, "cases")["state"] == "learn" and len(w.b.log("fix.watched")) == 1 and w.watch() is None
    assert [r[k] for k in ("verdict", "change", "low", "high")] == [effect.fix_effect((55, 60), (5, 60), (20, 60), (20, 60))[k] for k in ("verdict", "change", "low", "high")]


@pytest.mark.parametrize("before, after, note", [((60, 5), (60, 55), "more failures than before"), ((600, 300), (600, 300), "a useful improvement is ruled out")])
def test_a_fix_that_did_harm_or_nothing_opens_the_case_again(before, after, note):
    w = Watched().around(before, after).around((600, 300), (600, 300), key="other")
    r, c = w.watch(), w.b.get(w.case, "cases")
    assert r["helped"] is False and r["note"] == note and c["state"] == "investigate" and c["reopened"] == 1 and c["reopened_by_fix"] == w.fix["fix_id"] and w.b.log("case.reopened")[0]["detail"]["fix_id"] == w.fix["fix_id"] and w.b.get(w.fix)["state"] == "confirmed"


def test_what_cannot_be_told_is_looked_at_twice():
    w = Watched().around((3, 2), (3, 1))
    r = w.watch()
    f = w.b.get(w.fix)
    assert (r["helped"], r["final"], r["look"], r["compared_with"], r["control_before"]) == (None, False, 1, None, None) and f["state"] == "watching" and f["watch_until"] == util.iso(w.sent + timedelta(days=20)) and len(w.b.log("fix.watch_extended")) == 1 and r["note"] == "too few reactions to tell" and w.watch() is None
    util.set_now(w.sent + timedelta(days=20))
    r = w.watch()
    assert (r["helped"], r["final"], r["look"]) == (None, True, 2) and w.b.get(w.fix)["state"] == "confirmed" and w.b.get(w.case, "cases")["state"] == "learn"


def test_silence_and_complaints_alone_prove_nothing():
    r = Watched().talk(-3, 50, 40).talk(3, 0, 0, silent=9).watch()
    assert (r["helped"], r["note"], r["silent_after"], r["after"]) == (None, "nobody reacted to an answer after the fix", 9, None)
    r = Watched().around((300, 300), (300, 300)).around((300, 90), (300, 90), key="other").watch()
    assert r["helped"] is None and r["note"] == "people only complained, before and after"


@pytest.mark.parametrize("n, group", [(30, "subject area"), (29, "workspace")])
def test_the_comparison_is_as_near_as_it_is_large_enough(n, group):
    w = Watched().around((40, 30), (40, 10)).around((n, 10), (n, 10), key="other").around((40, 4), (40, 4), key="far", domain="hr")
    r = w.watch()
    assert r["compared_with"] == group and r["control_before"] == (round(10 / 30, 3) if group == "subject area" else round(14 / 69, 3))


def test_a_person_counts_once_with_the_last_thing_they_said():
    w = Watched().talk(-4, 5, 5, who="ann").talk(-3, 1, 0, who="ann").talk(3, 4, 0, who="ann").talk(4, 1, 1, who="ann").talk(5, 1, 0, who="bob", key="margin").talk(6, 1, 1, who="bob")
    r = w.watch()
    assert (r["before"], r["turns_before"], r["after"], r["turns_after"]) == (0.0, 1, 1.0, 2), "the region is one question asked in several ways"


def test_the_answer_that_was_picked_because_it_was_bad_does_not_count():
    w = Watched()
    w.b.store.update("turns_redacted", {"turn_id": w.case["turn_id"]}, {"time": util.iso(w.sent - timedelta(days=5))})
    w.talk(-8, 3, 3).talk(-3, 2, 1).talk(-8, 4, 2, key="margin").talk(3, 5, 1)
    r = w.watch()
    assert (r["turns_before"], r["before"], r["turns_after"]) == (6, 0.5, 5), "earlier answers of the other questions do count"


def test_both_sides_are_as_long_as_the_watch():
    w = Watched().talk(-11, 7, 7, key="margin").talk(-9, 3, 1, key="margin").talk(9, 2, 1).talk(0, 1, 1)
    r = w.watch()
    assert (r["turns_before"], r["turns_after"]) == (3, 3)
    again = Watched().talk(-9, 3, 1, key="margin").talk(-2, 2, 1, key="margin")
    again.b.add("activity_log", action="case.reopened", subject=again.case["case_id"], time=util.iso(again.sent - timedelta(days=4)), detail={})
    assert again.watch()["turns_before"] == 2, "the days before the case was opened again had another fix"


@pytest.mark.parametrize("day, state, before, after, others", [(-5, "confirmed", 2, 6, 1), (5, "watching", 5, 2, 1), (-15, "confirmed", 5, 6, 0)])
def test_days_shared_with_another_fix_are_left_out(day, state, before, after, others):
    w = Watched().talk(-8, 3, 1, key="margin").talk(-2, 2, 1, key="margin").talk(2, 2, 1).talk(8, 4, 1)
    c = w.b.case("learn", pattern_key="margin")
    w.b.fix(c, title="Something else", state=state, handed_off_at=util.iso(w.sent + timedelta(days=day)), watch_until="2030-01-01T00:00:00.000Z")
    r = w.watch()
    assert (r["turns_before"], r["turns_after"], r["other_fixes"]) == (before, after, others)
    if day == 5:
        assert r["final"] and r["helped"] is None and "another fix" in r["note"]


def test_questions_another_fix_touched_are_no_comparison():
    w = Watched().around((40, 30), (40, 10)).around((40, 10), (40, 10), key="other").around((40, 40), (40, 0), key="fixed").around((40, 40), (40, 0), key="sent_back")
    for key, state, day in (("fixed", "watching", 1), ("sent_back", "reverted", -30)):
        f = w.b.fix(w.b.case("learn", pattern_key=key), state=state, handed_off_at=util.iso(w.sent + timedelta(days=day)), watch_until="2030-01-01T00:00:00.000Z")
        w.b.add("activity_log", action="fix.rolled_back", subject=f["fix_id"], time=util.iso(w.sent - timedelta(days=20)), detail={})
    w.b.fix(w.b.case("learn", pattern_key="other"), "reply", "handed_off", handed_off_at=util.iso(w.sent))
    r = w.watch()
    assert (r["control_before"], r["control_after"], r["compared_with"]) == (0.25, 0.25, "subject area") and r["other_fixes"] == 0


def test_an_undone_fix_ends_the_days_that_can_be_compared():
    w = Watched().talk(-8, 3, 1, key="margin").talk(-2, 2, 1, key="margin").talk(2, 2, 1)
    f = w.b.fix(w.b.case("learn", pattern_key="margin"), title="Something else", state="reverted", handed_off_at=util.iso(w.sent - timedelta(days=30)))
    w.b.add("activity_log", action="fix.rolled_back", subject=f["fix_id"], time=util.iso(w.sent - timedelta(days=5)), detail={})
    assert w.watch()["turns_before"] == 2


def _sent_too(w, day, patch, key="margin"):
    return w.b.fix(w.b.case("learn", pattern_key=key), title=w.fix["title"], patch=patch, state="watching", handed_off_at=util.iso(w.sent + timedelta(days=day)), watch_until="2030-01-01T00:00:00.000Z")


@pytest.mark.parametrize("window, together, others, after", [("last_month", 2, 0, 6), ("last_quarter", 1, 1, 2)])
def test_the_same_title_with_another_change_behind_it_is_another_change(window, together, others, after):
    """An instruction for last month and one for last quarter have one title. The first takes no credit for the second."""
    w = Watched(patch={"part": "window", "to": "last_month"}).talk(2, 2, 1).talk(8, 4, 0)
    _sent_too(w, 5, {"part": "window", "to": window})
    r = w.watch()
    assert (r["sent_together"], r["other_fixes"], r["turns_after"]) == (together, others, after)


def test_judged_alone_the_other_sends_of_the_same_change_count_as_other_changes():
    """A different change came between two sends of the same one, so they cannot be taken together. Before this send the change
    was in place already: those days say nothing about how it was without it."""
    w = Watched().talk(-9, 3, 1, key="margin").talk(-5, 4, 1, key="margin").talk(-1, 2, 1, key="margin").talk(3, 5, 1).talk(8, 6, 1)
    _sent_too(w, -7, None), _sent_too(w, 6, None)
    w.b.fix(w.b.case("learn", pattern_key="margin"), title="Something else", state="confirmed", handed_off_at=util.iso(w.sent + timedelta(days=-3)), watch_until="2030-01-01T00:00:00.000Z")
    r = w.watch()
    assert (r["turns_before"], r["turns_after"], r["sent_together"], r["other_fixes"]) == (2, 5, 1, 3)


def test_one_fix_that_cannot_be_judged_does_not_stop_the_others(monkeypatch):
    w = Watched().around((60, 55), (60, 5)).around((60, 20), (60, 20), key="other")
    bad = w.b.fix(w.case, state="watching", handed_off_at=None, watch_until=util.iso())
    for _ in range(2):
        with pytest.raises(fixes.WatchIncomplete) as e:
            w.watch()
        assert [x["fix_id"] for x in e.value.results if x.get("error")] == [bad["fix_id"]] and "1 of" in str(e.value) and w.b.get(w.fix)["state"] == "confirmed" and w.b.get(bad)["state"] == "watching" and len(w.b.alerts("invariant_broken")) == 1
    assert len(w.b.log("fix.watch_failed")) == 2
    monkeypatch.setattr(fixes, "_settle", lambda *a: (_ for _ in ()).throw(LostLease("x")))
    with pytest.raises(LostLease):
        w.watch()


def test_a_watch_cut_short_is_finished_from_what_it_wrote():
    w = Watched()
    kept = {"helped": False, "final": True, "look": 1}
    w.b.store.update("fixes", {}, {"watch_result": kept})
    w.b.add("activity_log", action="fix.watched", subject=w.fix["fix_id"], detail={})
    assert w.watch() == {"fix_id": w.fix["fix_id"], **kept} and w.b.get(w.case, "cases")["reopened"] == 1 and len(w.b.log("fix.watched")) == 1
    w.b.store.update("fixes", {}, {"state": "watching"})
    w.watch()
    assert w.b.get(w.case, "cases")["reopened"] == 1, "opened again once"


@pytest.mark.parametrize("whose, day, reopened", [("another", 2, 0), ("its own", 2, 1), ("another", -2, 1)])
def test_a_case_somebody_reopened_is_left_to_them(whose, day, reopened):
    w = Watched()
    w.b.store.update("fixes", {}, {"watch_result": {"helped": False, "final": True}})
    w.b.add("activity_log", action="case.reopened", subject=w.case["case_id"], time=util.iso(w.sent + timedelta(days=day)), detail={"fix_id": w.fix["fix_id"] if whose == "its own" else "x"})
    w.watch()
    assert w.b.get(w.case, "cases")["reopened"] == reopened and w.b.get(w.fix)["state"] == "confirmed"


@pytest.mark.parametrize("mode, paused", [("auto", True), ("manual", False)])
def test_a_fix_sent_without_a_person_ends_that_permission_when_it_fails(monkeypatch, mode, paused):
    calls = []
    monkeypatch.setattr(fixes.approvals, "suspend", lambda *a: calls.append(a[2:]))
    w = Watched(mode=mode)
    w.b.store.update("fixes", {}, {"watch_result": {"helped": False, "final": True}})
    w.watch()
    assert bool(calls) is paused and (not calls or calls[0] == ("ontology_page", "a shipped fix did not help", w.fix["fix_id"]))


def test_counting_by_hand_gives_the_same():
    """Random histories, counted again in the plainest way."""
    rng = random.Random(4)
    for _ in range(25):
        w = Watched()
        opened = w.sent - timedelta(days=rng.choice([5, 20]))
        w.b.store.update("turns_redacted", {}, {"time": util.iso(opened)})
        rows = []
        for n in range(60):
            at, key, who = w.sent + timedelta(hours=rng.randrange(-260, 250)), rng.choice(["revenue", "margin", "x", "y"]), rng.choice("abcdef")
            basis = rng.choice([None, GOOD, BAD, ["rephrase"], ["share"], ["thumb_up", "rephrase"], ["odd"]])
            w.b.add("turns_redacted", turn_id=f"r{n}", time=util.iso(at), pattern_key=key, domain=rng.choice(["finance", "hr"]), person_hash=who, question="q")
            if basis:
                w.b.add("scores", turn_id=f"r{n}", basis=basis)
            rows.append((at, key, who, None if basis in (None, ["odd"]) else basis in (BAD, ["rephrase"])))
        r, now = w.watch(), w.sent + timedelta(days=10)
        want = {}
        for late in (False, True):
            last = {}
            for at, key, who, failed in sorted(rows, key=lambda x: x[0]):
                if key in ("revenue", "margin") and (at >= w.sent) is late and w.sent - timedelta(days=10) < at <= now and (key == "margin" or at > opened) and failed is not None:
                    last[who] = failed
            want[late] = (round(sum(last.values()) / len(last), 3) if last else None, len(last))
        assert ((r["before"], r["turns_before"]), (r["after"], r["turns_after"])) == (want[False], want[True])
