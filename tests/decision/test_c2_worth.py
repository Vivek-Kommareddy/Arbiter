"""Paid agents run only when something they could find would change the outcome."""
import random

import pytest

from agents.friday import agent as friday
from agents.friday import worth
from core import reasoning
from fixtures.foundry import harness
from rules import engine

T = "main.sales.orders"
RULES = {"live": engine.load_rules(), "v2": engine.load_rules(harness.RULES["v2"])}


def f(claim, c=0.9, **value):
    return {"agent": "x", "claim": claim, "value": value, "confidence": c}


RIGHT, WRONG = f("answer_correct", answer_value=100.0, verified_value=100.0), f("answer_incorrect", answer_value=80.0, verified_value=100.0)
PROVEN = f("context_cause", 0.88, sub_cause="wrong_source", asset=T, experiment="access_removed")
SURE = f("context_cause", 0.95, sub_cause="wrong_source", asset=T, experiment="access_removed")
FAILED = f("context_cause", sub_cause="access_gap", asset=T, experiment="status")
UNCHECKED = f("answer_unverifiable", reason="no_number")


# (agent, what is on the board, already held, the turn failed) -> worth paying for?
@pytest.mark.parametrize("agent,board,held,failed,worthwhile", [
    ("sceptic", [WRONG, PROVEN], [], False, True), ("sceptic", [WRONG, PROVEN], ["compound_cause"], False, False), ("sceptic", [UNCHECKED], [], False, False),
    ("sceptic", [RIGHT, f("source_healthy"), f("stated_expectation", direction="higher")], [], False, False),      # telling somebody they are mistaken: a person looks anyway
    ("analyst", [WRONG], [], False, True), ("analyst", [WRONG, PROVEN], [], False, False), ("analyst", [UNCHECKED], [], False, True), ("analyst", [FAILED], [], True, False),      # with no check at all, its own queries may still show whose figure the answer is
    ("repairer", [WRONG, PROVEN], [], False, True), ("repairer", [WRONG, PROVEN], ["agent_crashed"], False, False),
    ("repairer", [WRONG, f("no_context_cause", 0.7, observation="join", experiments=0)], [], False, True),      # nobody approved that cause: what the clause explains is what the person gets
    ("repairer", [WRONG, f("context_cause", 0.85, sub_cause="wrong_time_window", experiment="window_match")], [], False, True),
    ("diagnoser", [WRONG, SURE], ["agent_crashed"], False, True),      # a second cause changes no verdict, and is one more thing to fix
    ("diagnoser", [WRONG], ["agent_crashed"], False, True), ("diagnoser", [], [], True, True),
    ("reconciler", [WRONG, PROVEN], [], False, True), ("reconciler", [RIGHT], [], False, True), ("reconciler", [FAILED], [], True, False),
    ("hunter", [WRONG, PROVEN], ["compound_cause"], False, True)])      # how far it reaches is written into the fix
@pytest.mark.parametrize("which", list(RULES))
def test_what_is_worth_paying_for(agent, board, held, failed, worthwhile, which):
    assert worth.could_matter(agent, board, RULES[which], [], 0.7, held, failed) is worthwhile


def test_an_agent_that_could_only_turn_the_belief_is_worth_paying_for():
    """The rules would say the same whatever the Analyst finds. FRIDAY's belief would not, and that asks for a person too."""
    turned = lambda board, v: any(x["claim"] == "deep_dive" and x["value"].get("hypothesis") == "org_disagrees" for x in board)  # noqa: E731
    assert not worth.could_matter("analyst", [WRONG, PROVEN], RULES["live"], [], 0.7, [])
    assert worth.could_matter("analyst", [WRONG, PROVEN], RULES["live"], [], 0.7, [], doubted=turned)
    assert not worth.could_matter("analyst", [WRONG, PROVEN], RULES["live"], [], 0.7, ["agent_crashed"], doubted=turned), "a person is asked already"


def test_a_belief_asked_what_if_stays_as_it_is():
    b = reasoning.Belief().update({"verifier": "incorrect"})
    before = dict(b.p), dict(b.seen)
    after = b.with_more({"verifier": "incorrect", "forensic": "source"})
    assert (b.p, b.seen) == before and after.p == reasoning.Belief().update({"verifier": "incorrect", "forensic": "source"}).p


@pytest.mark.parametrize("agent", ["repairer", "diagnoser"])
def test_an_agent_whose_question_does_not_arise_says_so_itself(agent):
    """It costs nothing there, and what it says ("not applicable") is evidence that belief uses."""
    assert worth.could_matter(agent, [RIGHT], RULES["live"], [], 0.7, [])


@pytest.mark.parametrize("seed", range(6))
def test_an_agent_that_cannot_matter_yet_waits_for_what_the_others_find(make_world, monkeypatch, seed):
    """Whatever order learned beliefs give, no agent is left out whose finding would have held the case at the end."""
    from test_c2_holds import Says

    from core import pipeline
    order = random.Random(seed).sample(list(friday.ROSTER), len(friday.ROSTER))
    if seed == 0:       # the order that lost the evidence: the Reconciler, when all that is known is a wrong figure
        order.sort(key=lambda a: a != "reconciler")
    seen = {}
    for always in (False, True):
        with monkeypatch.context() as m:
            m.setattr(friday, "_order", lambda belief, agents, favourite: sorted(agents, key=order.index))
            m.setitem(friday.ROSTER, "reconciler", Says(friday.ROSTER["reconciler"], ("check_conflict", {"between": "second_route"}, 0.9)))
            m.setitem(friday.ROSTER, "forensic", Says(friday.ROSTER["forensic"], ("sql_unavailable", {"reason": "no_sql"}, 0.9)))      # nothing names a cause before the Diagnoser
            if always:
                m.setattr(worth, "could_matter", lambda *a, **k: True)
            w = make_world(reruns=True)
            case = w.case_for("D1")
            pipeline.advance(w.store, w.base, w.platform, case["case_id"])
            v = w.verdict(case["case_id"])
            seen[always] = v["verdict"], v["sub_cause"], "check_conflict" in v["review_reasons"], v["skipped_review"]
    assert seen[False] == seen[True] == ("ai_wrong", "wrong_source", True, False)


def test_every_paid_agent_but_the_verifier_has_its_answers_listed_and_each_fits_its_charter():
    from board.findings import Finding
    for agent, e in reasoning.EXPERIMENTS.items():
        answers = worth._answers(agent, {"answer_incorrect"}, False)
        assert (answers is None) == (e["cost"] == 0 or agent == "verifier"), agent
        for f_ in [f_ for a in answers or [] for f_ in a]:
            assert f_["claim"] in friday.charter(agent)["claims"]
            Finding(agent, f_["claim"], f_["value"], [], f_["confidence"]).validate()


def test_a_skipped_agent_is_told_why_and_the_verdict_is_the_one_it_would_have_been(make_world, monkeypatch):
    from fixtures.sim import SimPlatform
    monkeypatch.setattr(SimPlatform, "_runs", property(lambda self: 0, lambda self, n: None), raising=False)      # the same question gets the same answer in both worlds, however many were asked before it
    runs = {}
    for whole in (False, True):
        with monkeypatch.context() as m:
            if whole:
                m.setattr(worth, "could_matter", lambda *a, **k: True)
            w = make_world(reruns=True, investigate=True, copied=False)
            case_of = {c["case_id"]: c["pattern_key"] for c in w.store.select("cases")}
            ended = sorted((case_of[v["case_id"]], v["verdict"], v["sub_cause"] or "", v["skipped_review"]) for v in w.store.select("verdicts", {"superseded": False}))
            skipped = [x["payload"]["agent"] for x in w.store.select("messages", {"kind": "skip"}) if x["payload"]["reason"] == "cannot_change_the_outcome"]
            spent = sum(x["cost"] or 0 for x in w.store.select("findings"))
        runs[whole] = ended, skipped, spent
    assert runs[False][0] == runs[True][0] and runs[False][0] and runs[False][1] and not runs[True][1]
    assert runs[False][2] <= runs[True][2]


@pytest.mark.parametrize("kind,how,clause", [("aggregate", "other", "aggregate"), ("join", "lines", "join"), ("context", "over", "filter"), ("context", "segment", "filter")])
def test_a_cause_nobody_approved_reaches_the_person_with_the_clause_and_the_whole_gap(kind, how, clause):
    """Held for a person, as it must be. What they get is the one clause that puts the figure right, and nothing left to explain."""
    from fixtures.foundry import families
    found = next(s for n in ("proposed_causes", "lost_context") for s in families.drawn(n, 60, 5) if [(x.kind, x.how) for x in s.faults] == [(kind, how)])
    for rules in ("current", "v2"):
        r = harness.run(found, False, rules, keep=True)
        said = [x["value"] for x in r.detail["store"].select("findings", {"agent": "repairer"})]
        assert r.said.reviewed and {"clause": clause, "matches": True, "alternatives": 1}.items() <= next(x for x in said if "clause" in x).items()
        assert abs(next(x["share"] for x in said if x.get("part") == "unexplained")) < 0.05
