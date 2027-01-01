"""Places in the product where a planted fault went unnoticed by every other test. Invented data only.

Each test here looks at what comes out, and fails for one or more faults of tests/mutants.yaml. A repeated case differs in its input."""
from datetime import timedelta

import pytest

from agents.base import Ctx
from core import approvals, fixes, recalls, util
from core.platform import Answer, Verified
from fixtures.foundry import calendar as cal
from fixtures.foundry import harness
from fixtures.foundry.spec import Scenario, plant
from intake import pipeline as intake


def days(k: float) -> str:
    return util.iso(util.now() + timedelta(days=k))


# ---- the time of the question -----------------------------------------------------------------------
@pytest.mark.parametrize("said, delay", [(None, 72), ("window:previous", 72), ("stale:half", 72)])
def test_every_check_of_an_answer_is_made_as_of_the_day_it_was_given(said, delay, monkeypatch):
    """The case is worked days later, on another day of another week. No check may slip to the day it is worked."""
    from fixtures.foundry.platform import ScenarioPlatform
    when = []
    for name in ("verify", "asset_health"):
        real = getattr(ScenarioPlatform, name)
        monkeypatch.setattr(ScenarioPlatform, name, lambda self, what, at=None, *a, _real=real, _name=name: when.append((_name, at)) or _real(self, what, at, *a))
    s = Scenario(faults=plant(said) if said else (), delay=delay)
    harness.run(s, False)
    asked = cal.asked_at(s.clock).timestamp()
    assert {n for n, _ in when} == {"verify", "asset_health"}
    late = [(n, at) for n, at in when if at is None or abs(util.parse_ts(at).timestamp() - asked) > 3600]
    assert not late, "a check was made as of another day than the question's"


# ---- who thinks what of an answer --------------------------------------------------------------------
@pytest.mark.parametrize("order", ["down_then_up", "up_then_down", "old_one_arrives_late"])
def test_the_last_thumb_of_a_person_counts_whenever_it_arrives(order, make_world):
    w, now = make_world(), util.now()
    turn = next(t["turn_id"] for t in w.store.select("turns", order="time desc") if w.store.get("signals", t["turn_id"])["thumb"] is None)

    def thumb(value, minutes_ago):
        w.store._run("INSERT INTO src_genie_one_annotations (annotation_id, trace_id, user, value, created_at) VALUES (?, ?, 'person@example.invalid', ?, ?)",
                     [f"later-{value}", turn, f"thumbs_{value}", util.iso(now - timedelta(minutes=minutes_ago))])
        intake.run(w.store, w.base)
        return w.store.get("signals", turn)["thumb"]
    if order == "old_one_arrives_late":
        assert (thumb("up", 1), thumb("down", 20)) == ("up", "up"), "an older thumb that arrives later changes nothing"
    else:
        first, _, second = order.split("_")
        assert (thumb(first, 20), thumb(second, 1)) == (first, second)


# ---- a fix ---------------------------------------------------------------------------------------------
def _waiting(w):
    return next(f for f in w.store.select("fixes", {"state": "awaiting_approval"}) if f["type"] != "recall_notice")


def test_what_leaves_is_word_for_word_what_was_approved(make_world, monkeypatch):
    w = make_world(outbound=True, investigate=True)
    fix, sent, p = _waiting(w), [], w.platform
    monkeypatch.setattr(p, "send", lambda f, case: sent.append(f) or {"ref": "t-1", "undo": {}})
    approvals.decide(w.store, w.base, p, fix["fix_id"], "approver@example.invalid", "approved", "Read in full, and it is correct.")
    assert len(sent) == 1
    assert {k: sent[0][k] for k in ("type", "title", "target", "draft")} == {k: fix[k] for k in ("type", "title", "target", "draft")}


@pytest.mark.parametrize("after, status, passes", [("right", "passed", 1), ("wrong", "failed", 0), ("no figure", "failed", 0)])
def test_only_an_answer_seen_to_be_right_proves_a_fix(after, status, passes, make_world, monkeypatch):
    """With the fix, Genie gives the right figure, a wrong one, or none that can be read. Only the first proves anything."""
    w = make_world(reruns=True, investigate=True)
    fix = next(f for f in w.store.select("fixes") if f["type"] in approvals.PROVABLE and w.verdict(f["case_id"])["sub_cause"] != "should_have_asked")
    p, cfg = w.platform, w.cfg
    text = {"right": "It was 100.", "wrong": "It was 250.", "no figure": "That depends on what you mean."}[after]
    monkeypatch.setattr(p, "verify", lambda *a: Verified(100.0))
    answer = lambda said: Answer(said, util.extract_number(said))  # noqa: E731
    monkeypatch.setattr(p, "ask", lambda q, identity, candidate=None: answer("It was 7." if q == "beside" else text if candidate else "It was 250."))
    w.store.delete("benchmark", {"state": "active"})
    w.store.insert("benchmark", {"benchmark_id": "b1", "question": "beside", "pattern_key": "beside", "verified_value": 7.0, "assets": [], "state": "active", "created_at": util.iso()})
    case = w.store.get("cases", fix["case_id"])
    proof = fixes._prove(Ctx(w.store, cfg, p, case), fix, w.verdict(case["case_id"]))
    assert proof["status"] == status and proof["failing"]["after_pass"] == passes * proof["failing"]["total"] and proof["failing"]["before_pass"] == 0


@pytest.mark.parametrize("people, liked, helped", [(1, 1, None), (2, 2, None), (2, 0, None), (3, 3, None), (40, 36, True), (40, 4, False)])
def test_a_fix_is_judged_on_enough_people_or_not_at_all(people, liked, helped, make_world):
    """Half of the answers failed before. The questions the fix does not touch fail as often after it as before."""
    w = make_world(outbound=True, investigate=True)
    fix = next(f for f in w.store.select("fixes") if f["type"] in approvals.PROVABLE)
    case = w.store.get("cases", fix["case_id"])
    like, score = w.store.select("turns_redacted", {"pattern_key": case["pattern_key"]}, limit=1)[0], w.store.select("scores", limit=1)[0]
    # nothing but the invented answers, before the hand-off and after it, each by another person
    w.store.delete("turns_redacted", {"time": (">", days(-10))})
    w.store.update("turns_redacted", {"pattern_key": case["pattern_key"]}, {"pattern_key": "elsewhere"})
    w.store.delete("findings", {"case_id": case["case_id"], "claim": "failure_region"})
    own, other = case["pattern_key"], "untouched"
    answers = [(own, -9, i < 20) for i in range(40)] + [(own, -3, i < liked) for i in range(people)] + [(other, at, i < 20) for at in (-9, -3) for i in range(40)]
    for k, (key, when, good) in enumerate(answers):
        w.store.insert("turns_redacted", {**like, "turn_id": f"seen-{k}", "pattern_key": key, "time": days(when), "person_hash": f"p{k}", "conversation_id": f"s{k}"})
        w.store.insert("scores", {**score, "turn_id": f"seen-{k}", "basis": ["thumb_up" if good else "thumb_down"]})
    w.store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "watching", "handed_off_at": days(-5), "watch_until": days(-1), "mode": "manual"})
    out = next(x for x in fixes.watch(w.store, w.cfg, w.platform) if x["fix_id"] == fix["fix_id"])
    assert (out["helped"], out["turns_before"], out["turns_after"]) == (helped, 40, people)
    assert (w.store.get("cases", case["case_id"])["state"] == "investigate") == (helped is False), "only a fix that was seen not to help opens the case again"


# ---- a recall -------------------------------------------------------------------------------------------
def test_an_answer_that_was_right_when_it_was_given_is_not_recalled(make_world, monkeypatch):
    """The figure has moved on since. Only what was wrong on its own day is recalled."""
    w = make_world(investigate=True)
    case = next(c for c in w.store.select("cases", {"cause": "ai_wrong"}) if not w.store.select("recalls", {"case_id": c["case_id"]}))
    origin, p = w.store.get("turns", case["turn_id"]), w.platform
    for name, answer in (("fine_then", 100), ("wrong_then", 300)):
        w.store.insert("turns", {**origin, "turn_id": name, "conversation_id": name, "time": days(1), "answer": f"It was {answer}."})
    monkeypatch.setattr(p, "verify", lambda q, at=None, asked=None: Verified(100.0 if at and abs((util.parse_ts(at) - util.parse_ts(days(1))).total_seconds()) < 60 else 200.0))
    found = {r["turn_id"]: r["corrected_value"] for r in recalls.sweep(w.store, w.cfg, p, case)}
    assert "fine_then" not in found and found["wrong_then"] == 100


# ---- the supervisor --------------------------------------------------------------------------------------
@pytest.mark.parametrize("belief, held", [(0.79, False), (0.81, True), (0.9, True), (0.98, True)])
def test_a_belief_of_four_in_five_against_the_rules_calls_a_person(belief, held, make_world):
    """The rules decide. When the supervisor is this sure of something else, a person looks."""
    from agents.friday import agent as friday
    w = make_world(investigate=True)
    case = next(c for c in w.store.select("cases", {"cause": "ai_wrong"}))
    findings = w.store.select("findings", {"case_id": case["case_id"]}, order="created_at asc")
    sure = type("Belief", (), {"p": {"data_wrong": belief}, "seen": {}, "ranked": lambda self: [("data_wrong", belief)]})()
    assert ("belief_disagrees_with_rules" in friday._compare(w.store, w.cfg, case, sure, findings, False)) is held
