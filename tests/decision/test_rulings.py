"""What people settled earlier may not decide, or keep from a person, what the evidence of a new case does not show.

Three ways it could: a ruling on definitions that is in force, earlier cases that ended the same way, and what confirmed cases taught."""
import re
from dataclasses import replace

import pytest

from core import duties, learning, pipeline, review, util
from core.config import effective
from fixtures.foundry import harness
from fixtures.foundry.spec import AI, DATA, UNKNOWN, Scenario, plant
from rules import engine, precedents

GOV, WHY = "gov@example.invalid", "Agreed by both teams in May."
FAULTS = [f"{kind}:{hows[0]}" for kind, hows in {**AI, **UNKNOWN, **DATA}.items()]
NEEDS = {"knowledge": {"page": "absent"}, "context": {"conversation": "follow_up", "segment": "region"}}        # what makes such a fault possible at all


def in_force(*scopes):
    def prepare(store, platform):
        case = store.select("cases")[0]
        for scope in scopes:
            store.insert("precedents", {"precedent_id": f"prec_{scope}", "pattern_key": case["pattern_key"] if scope == "pattern" else None, "domain": None, "verdict": "org_disagrees", "decision": "Net.", "binding": True,
                                        "cases": [], "case_count": 0, "state": "active", "decided_at": util.ago(days=9), "last_seen": util.iso(), "scope": scope, "metric": platform.c.token["net_amount"]})
    return prepare


def said(s, rules="current", prepare=None):
    r = harness.run(s, rules=rules, prepare=prepare)
    return r.said.primary, r.said.contributing, r.said.reviewed, set(r.reasons), r.confidence


@pytest.mark.parametrize("rules", ["current", "approved"])
@pytest.mark.parametrize("fault", FAULTS)
def test_a_ruling_hides_no_fault(fault, rules):
    """The ruling is in force for this very question and for its metric. Every fault is named, or put to a person, as if it were not there."""
    s = Scenario(faults=plant(fault), **NEEDS.get(fault.split(":")[0], {}))
    assert said(s, rules, in_force("pattern", "metric")) == said(s, rules)


@pytest.mark.parametrize("scope", ["pattern", "metric"])
def test_a_ruling_settles_the_dispute_it_was_made_for(scope):
    s = Scenario(faults=plant("definition:other"), definitions=2, told="full", raters="split")
    r, plain = harness.run(s, rules="approved", prepare=in_force(scope)), harness.run(s, rules="approved")
    assert (r.said.verdict, r.rule, r.confidence) == ("org_disagrees", "binding_precedent", 0.95) and plain.rule == "org_other_definition" and plain.confidence < 0.95
    assert r.reasons == plain.reasons == ("answer_matches_other_definition",), "whether the answer really follows that definition is still for a person to say"
    two = Scenario(faults=plant("definition:other", "stale:half"), definitions=2, told="full", raters="split")
    assert said(two, "approved", in_force(scope)) == said(two, "approved"), "the table was stale as well, and the ruling says nothing about that"


def test_a_case_investigated_again_is_not_settled_by_its_old_findings(monkeypatch):
    """The case was a dispute once. The question comes again with another fault: what was found then is no evidence about it."""
    def was_a_dispute(store, platform):
        in_force("pattern")(store, platform)
        store.insert("findings", {"finding_id": "old", "case_id": store.select("cases")[0]["case_id"], "agent": "reconciler", "claim": "dual_definition", "value": {"definitions": 2}, "confidence": 0.9, "created_at": util.ago(days=5)})
    s = Scenario(faults=plant("source:legacy"))
    assert said(s, prepare=was_a_dispute) == said(s) and said(s)[0] == "ai_wrong/wrong_source"


def test_earlier_cases_never_lift_a_verdict_over_the_bar():
    find = lambda c: [{"agent": "a", "claim": "answer_incorrect", "value": {"answer_value": 1.0, "verified_value": 2.0}, "confidence": c}, {"agent": "b", "claim": "context_cause", "value": {"sub_cause": "wrong_source"}, "confidence": 0.9}]  # noqa: E731
    same = [{"precedent_id": "p", "verdict": "ai_wrong", "sub_cause": "wrong_source", "state": "active", "binding": False}]
    low, high = (engine.decide(find(c), precedents=same) for c in (0.69, 0.8))
    assert (low["confidence"], low["needs_review"]) == (0.69, True) and high["confidence"] == 0.83


# ---- who makes, changes and ends a ruling ------------------------------------------------------------------------------
@pytest.fixture
def ruled(store, cfg, monkeypatch):
    """A question people do not agree about, and the click that rules on it."""
    monkeypatch.setattr(duties, "check", lambda *a, **k: None)
    store.insert("cases", {"case_id": "case_1", "pattern_key": "net revenue last month", "domain": "finance", "cause": "org_disagrees", "state": "close", "planted": False, "turn_ids": []})
    return lambda text="Net stands.", **kw: review.rule_on_definition(store, cfg, "case_1", GOV, text, WHY, **kw)


def approve(store, cfg, yes=True):
    p, = store.select("proposals", {"state": "proposed"})
    return learning.decide_proposal(store, cfg, p["proposal_id"], "admin@example.invalid", yes, WHY)


def test_a_ruling_on_one_question_waits_for_an_admin_like_any_other(store, cfg, ruled):
    pid = ruled()
    assert store.get("precedents", pid)["state"] == "proposed" and precedents.on_question(store, "net revenue last month") is None
    p, = store.select("proposals")
    assert (p["kind"], p["change"]["case_id"], p["replay"]) == ("metric_ruling", "case_1", {"cases": 1}) and "net revenue" not in str(p).lower(), "the words of the question stay out of the log"
    with pytest.raises(ValueError, match="already waiting"):
        ruled()
    approve(store, cfg)
    assert precedents.on_question(store, "net revenue last month")["precedent_id"] == pid and precedents.on_question(store, "another question") is None
    new = (ruled("Gross stands."), approve(store, cfg))[0]
    assert [store.get("precedents", x)["state"] for x in (pid, new)] == ["superseded", "active"]
    refused = (ruled("Neither of them."), approve(store, cfg, False))[0]
    assert store.get("precedents", refused)["state"] == "rejected" and precedents.on_question(store, "net revenue last month")["precedent_id"] == new


def test_a_ruling_on_one_question_can_have_an_end_and_can_be_ended(store, cfg, ruled):
    pid = ruled(expires_at=util.ago(days=-30))
    approve(store, cfg)
    at = lambda days: precedents.on_question(store, "net revenue last month", util.ago(days=-days))  # noqa: E731
    assert at(1)["precedent_id"] == pid and at(31) is None
    precedents.end(store, pid, "admin@example.invalid", "note_1")
    assert at(1) is None and store.select("activity_log", {"action": "precedent.ended"})[0]["detail"] == {"reason": "note_1"}
    with pytest.raises(ValueError, match="not in force"):
        precedents.end(store, pid, "admin@example.invalid", "note_1")


def test_a_ruling_that_has_run_out_is_not_ended_again(store, cfg, ruled):
    """Its end is on record. A late click may not move it to today, as if the ruling had held until then."""
    pid = ruled(expires_at=util.ago(days=-30))
    approve(store, cfg)
    store.update("precedents", {"precedent_id": pid}, {"effective_from": util.ago(days=60), "expires_at": util.ago(days=10)})
    before = store.get("precedents", pid)
    with pytest.raises(ValueError, match="already ended"):
        precedents.end(store, pid, "admin@example.invalid", "note_1")
    assert store.get("precedents", pid) == before and not store.select("activity_log", {"action": "precedent.ended"})


def test_a_ruling_that_has_run_out_is_shown_nowhere_as_the_decision(store, cfg, ruled):
    """The night that marks it as expired may be hours away."""
    from app.backend import views
    pid = ruled(expires_at=util.ago(days=-30))
    approve(store, cfg)
    store.insert("verdicts", {"verdict_id": "v1", "case_id": "case_1", "verdict": "org_disagrees", "superseded": False, "created_at": util.iso()})
    shown = lambda: views.contested(store, cfg)["items"][0]["decision"]  # noqa: E731
    assert shown()["precedent_id"] == pid
    store.update("precedents", {"precedent_id": pid}, {"expires_at": util.ago(days=1)})
    assert shown() is None


def test_ending_a_ruling_says_what_applies_from_then_on(store, cfg, ruled):
    """One for a limited time only set the standing one aside. When it ends, disputes do not go to a person: the standing one applies again."""
    from app.backend import governance
    first, admin = (ruled(), approve(store, cfg))[0], {"email": "admin@example.invalid"}
    short = (ruled("Gross until the audit.", expires_at=util.ago(days=-30)), approve(store, cfg))[0]
    assert precedents.on_question(store, "net revenue last month")["precedent_id"] == short
    assert governance.end(store, admin, short, "The audit is over.")["sentence"] == "Ended. Another ruling applies from now on: " + store.get("precedents", first)["decision"]
    assert governance.end(store, admin, first, "Both teams were wrong.")["sentence"].endswith("goes to a person.")


def test_a_ruling_that_cannot_be_made_is_not_in_the_log(store, cfg, ruled):
    with pytest.raises(ValueError, match="must end after it starts"):
        ruled(expires_at=util.ago(days=1))
    assert not store.select("activity_log") and not store.select("precedents") and not store.select("proposals")


@pytest.mark.parametrize("verdict, sub_cause", [("ai_wrong", "wrong_source"), ("org_disagrees", None)])
def test_a_case_that_closes_leaves_a_ruling_as_it_is(store, cfg, ruled, verdict, sub_cause):
    pid = ruled()
    approve(store, cfg)
    before = store.get("precedents", pid)
    for n in (2, 3):
        store.insert("cases", {"case_id": f"case_{n}", "pattern_key": "net revenue last month", "domain": "finance", "cause": verdict, "state": "learn", "planted": False, "turn_ids": []})
        store.insert("verdicts", {"verdict_id": f"v{n}", "case_id": f"case_{n}", "verdict": verdict, "sub_cause": sub_cause, "superseded": False, "rule": "r", "created_at": util.iso()})
        own = precedents.record(store, store.get("cases", f"case_{n}"), {"verdict": verdict, "sub_cause": sub_cause}, "no fix shipped")
    assert store.get("precedents", pid) == before and own != pid and store.get("precedents", own)["cases"] == ["case_2", "case_3"]


# ---- what one confirmed case teaches -----------------------------------------------------------------------------------
def near(company, **kw):
    """Genie One adds up every order that is NOT complete. By chance that comes within two hundredths of the gross figure, which is another certified definition."""
    s = Scenario(definitions=2, told="full", company=company)
    facts = harness.planted(s)
    sql = facts["turn"]["sql"]
    done = re.search(r"\S+ = '[^']*'", sql)[0]
    gross = facts["platform"].figure(replace(facts["platform"].plan(facts["platform"].intent, facts["platform"].at), column="gross"), facts["platform"].at)
    figure = round(gross * 0.9943, 2)
    turn = {**facts["turn"], "sql": sql.replace(done, f"NOT ({done})"), "value": figure, "text": f"It was {figure:,.2f}."}
    return harness.run(s, rules="approved", facts={**facts, "turn": turn, "given": figure}, **kw)


def test_one_confirmed_case_releases_no_hold():
    """A figure that comes near another definition's by chance. Only the belief objects. One click that calls it a dispute must not silence it."""
    first = near(0, keep=True)
    store = first.detail["store"]
    assert (first.said.verdict, first.said.reviewed, first.reasons) == ("org_disagrees", True, ("belief_disagrees_with_rules",))
    pipeline.review(store, effective(harness.base(), store), first.detail["platform"], store.select("cases")[0]["case_id"], "reviewer@example.invalid", "confirmed", "Looks like the two definitions.")
    memory = store.select("memory")
    assert any(m["kind"] == "likelihood" for m in memory)
    for company in (0, 7):
        again = near(company, prepare=lambda s, p: s.insert_absent("memory", memory))
        assert again.said.reviewed and "belief_disagrees_with_rules" in again.reasons
