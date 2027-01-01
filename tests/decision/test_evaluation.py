"""The gate on a change to the rules, the replay of the agents, and the way a rule set comes in and goes out."""
import random
from dataclasses import replace
from pathlib import Path

import pytest

from agents.friday.agent import ROSTER
from agents.verifier import reading
from board.findings import Finding
from core import evals, learning, stats, util
from core.log import setting
from rules import engine
from tests.decision.worlds import at_most, size

ADMIN, WHY = "admin@example.invalid", "Scored and read through."
V2 = engine.load_rules(Path(engine.RULES_PATH).with_name("challenger.yaml"))


def _item(i, label="ai_wrong:wrong_source", confidence=0.9, claims=("answer_incorrect", "context_cause")):
    values = {"answer_incorrect": {"verified_value": 5.0, "answer_value": 9.0}, "context_cause": {"sub_cause": "wrong_source"}, "source_unhealthy": {"asset": "t"}, "answer_correct": {}}
    return {"item_id": f"c{i}", "case_id": f"c{i}", "label": label, "source": "reviewer", "strength": "reviewer", "causes": [label], "precedents": [], "domain": "claims", "frozen_at": util.iso(),
            "findings": [{"agent": "a", "claim": c, "value": values[c], "confidence": confidence, "agent_version": "1"} for c in claims]}


@pytest.fixture()
def labelled(make_world):
    """An investigated workspace with every labelled case frozen."""
    w = make_world(investigate=True)
    assert evals.freeze(w.store, w.cfg)["size"] >= 30
    return w


# ---- the gate -------------------------------------------------------------------------------------------
def test_too_few_labels_never_pass_a_change_and_the_result_says_how_many_are_missing(store, cfg):
    store.insert("eval_set", [_item(i) for i in range(20)])
    out = evals.run(store, cfg, "fewer reviews", "what_if", threshold=0.5, save=False)
    assert not out["passed"] and out["metrics"]["escaped"] == 0 and out["reasons"][0].startswith("needs 39 more labels")
    store.insert("eval_set", [_item(i) for i in range(20, 59)])
    out = evals.run(store, cfg, "fewer reviews", "what_if", threshold=0.5, save=False)
    assert out["passed"] and "at most 5.0%" in out["reasons"][0]
    assert evals.run(store, cfg, "more reviews", "what_if", threshold=0.9, save=False)["passed"]


def test_a_change_that_lets_one_known_mistake_through_is_refused_whatever_else_it_mends(store, cfg):
    store.insert("eval_set", [_item(i) for i in range(200)] + [_item(900, "data_wrong", 0.6)])
    out = evals.run(store, cfg, "fewer reviews", "what_if", threshold=0.5, save=False)
    assert not out["passed"] and any("wrong verdict that skips review" in r for r in out["reasons"])
    assert [(c["case_id"], c["escapes_now"], c["escapes"], c["review_now"], c["review"]) for c in out["changes"]] == [("c900", False, True, True, False)]


def test_the_gate_rarely_passes_a_change_that_is_worse_than_the_limit():
    """A change whose true rate of new escapes sits just above the limit, scored on label sets of random size."""
    rng, n, passed = random.Random(4), size(4000), 0
    limit = evals.ESCAPE_LIMIT
    for _ in range(n):
        labels = rng.choice([20, 59, 80, 150, 300])
        new = sum(rng.random() < limit + 0.001 for _ in range(labels))
        base = {"n": labels, "accuracy": 1.0, "escaped_rate": 0.0, "review_rate": 0.5, "escaped_ids": [], "right_ids": []}
        passed += evals._judge_change({**base, "escaped_rate": new / labels, "escaped_ids": list(range(new))}, base, limit, None)[0]
    at_most("gate: a change just above the limit passes", passed, n, 0.05)


def test_a_change_that_makes_the_rules_less_accurate_is_refused_though_a_person_reads_it():
    base = {"n": 1000, "accuracy": 0.95, "escaped_rate": 0.0, "review_rate": 0.5, "escaped_ids": [], "right_ids": list(range(950))}
    passed, why = evals._judge_change({**base, "accuracy": 0.9, "right_ids": list(range(900))}, base, 0.05, None)
    assert not passed and "accuracy falls from 95% to 90%" in why[0]
    passed, why = evals._judge_change({**base, "accuracy": 0.94, "right_ids": list(range(940))}, base, 0.05, "it is safe")
    assert not passed and "breaks 10 right verdicts and mends 0" in why[0]
    assert evals._judge_change({**base, "right_ids": list(range(5, 954))}, base, 0.05, None)[0]            # five broken and four mended is chance


def test_scores_carry_their_ranges(store, cfg):
    store.insert("eval_set", [_item(i) for i in range(10)])
    m = evals.run(store, cfg, "now", save=False)["metrics"]
    assert m["accuracy_range"] == [round(x, 4) for x in stats.binom_interval(m["accuracy"] * 10, 10)] and m["escaped_upper"] == round(stats.upper(m["escaped"], 10), 4)
    assert m["needs_labels"] == stats.needed(evals.ESCAPE_LIMIT) - 10


def test_with_next_to_no_labels_the_night_reports_a_shortage_and_raises_no_alarm(store, cfg):
    store.insert("eval_set", [_item(i) for i in range(3)])
    out = evals.nightly(store, cfg)
    assert not out["passed"] and "needs 5 more labels" in out["reasons"][0]
    assert not store.select("alerts") and not store.select("eval_runs")


# ---- the replay of the agents -----------------------------------------------------------------------------
def test_agents_that_read_as_before_pass_and_cost_nothing(labelled):
    w = labelled
    before = (w.store.count("findings"), w.store.count("reruns"), w.store.select("eval_set"))
    out = evals.evidence_replay(w.store, w.cfg, w.platform)
    assert out["passed"], out["reasons"]
    assert out["metrics"]["n"] >= 30 and w.store.select("eval_runs", {"subject": "evidence"}) and out["reasons"] == [f"{out['metrics']['n']} stored turns were read again and read as before"]
    assert (w.store.count("findings"), w.store.count("reruns"), w.store.select("eval_set")) == before
    night = evals.nightly(w.store, w.cfg, w.platform)
    assert night["evidence"]["passed"] and "evidence" not in evals.nightly(w.store, w.cfg)


def _blind(run):
    return lambda self, ctx: []


def _crashing(run):
    def broken(self, ctx):
        raise KeyError("planted")
    return broken


def _confused(run):
    def wrong(self, ctx):
        out = run(self, ctx)
        for f in out:
            if f.claim == "context_cause":
                f.value = {**f.value, "sub_cause": "tool_error"}
            if f.claim == "sql_diff":
                f.value = {**f.value, "kind": "none"}
        return out
    return wrong


def _inventing(claim, value, confidence=0.88):
    """Everything it found, and one false finding more."""
    def plant(run):
        def more(self, ctx):
            return run(self, ctx) + [Finding(self.name, claim, dict(value), [], confidence)]
        return more
    return plant


def _without(claim):
    return lambda run: lambda self, ctx: [f for f in run(self, ctx) if f.claim != claim]


def _changing(claim, **values):
    def plant(run):
        def changed(self, ctx):
            out = run(self, ctx)
            for f in out:
                if f.claim == claim:
                    f.value = {**f.value, **values}
            return out
        return changed
    return plant


@pytest.mark.parametrize("agent,plant", [("forensic", _blind), ("forensic", _crashing), ("forensic", _confused), ("reader", _blind), ("reader", _crashing),
                                         ("forensic", _inventing("sql_diff", {"kind": "source", "expected": "x", "found": "y", "tables": [], "joins": 0})), ("reader", _inventing("context_lost", {"slot": "window"})),
                                         ("tracer", _blind), ("tracer", _crashing), ("tracer", _without("rating_split")), ("tracer", _changing("rating_split", teams_up=[], teams_down=[])),
                                         ("tracer", _changing("impact", tier=0, follow_ups=0, shared=False)), ("tracer", _inventing("rating_split", {"teams_up": ["a"], "teams_down": ["b"], "ratings": 9, "follows_team_lines": True}))])
def test_a_planted_fault_in_an_agent_turns_the_replay_red(labelled, monkeypatch, agent, plant):
    w, cls = labelled, type(ROSTER[agent])
    if plant is not _crashing and not any(f["agent"] == agent for i in w.store.select("eval_set") for f in i["findings"]):
        pytest.fail(f"{agent} posted nothing on the labelled cases, so nothing here can notice it")
    monkeypatch.setattr(cls, "run", plant(cls.run))
    out = evals.evidence_replay(w.store, w.cfg, w.platform)
    assert not out["passed"] and any(agent in r or "decided" in r for r in out["reasons"]), out["metrics"]["agents"]
    night = evals.nightly(w.store, w.cfg, w.platform)
    assert not night["evidence"]["passed"] and any("read stored turns differently" in a["message"] for a in w.store.select("alerts", {"kind": "eval_regression"}))
    assert night["passed"]          # the frozen findings alone would never have shown it


def test_more_reactions_are_no_fault_of_the_agent_that_counts_them(labelled):
    """Two more people reacted to a question since, and one old similar answer has expired. The run passes and says what differs."""
    w = labelled
    case = next(c for c in w.store.select("cases") if w.store.get("eval_set", c["case_id"]) and w.store.count("turns_redacted", {"pattern_key": c["pattern_key"]}) > 1)
    w.store.update("signals", {"turn_id": case["turn_id"]}, {"follow_ups": 7, "share": True})
    other = next(t for t in w.store.select("turns_redacted", {"pattern_key": case["pattern_key"]}) if t["turn_id"] not in case["turn_ids"])
    w.store.delete("turns_redacted", {"turn_id": other["turn_id"]})
    out = evals.evidence_replay(w.store, w.cfg, w.platform, save=False)
    assert out["passed"], out["reasons"]
    old, more, less = ({"claim": "impact", "value": {"tier": 2, "similar_turns": n, "follow_ups": f}} for n, f in ((9, 1), (4, 3), (9, 0)))
    assert evals._still_says(old, more) and not evals._still_says(old, less)
    assert "tracer in 3" in evals._unchanged(40, {"tracer": {"changed": 3}, "reader": {"changed": 0}}) and "as before" not in evals._unchanged(40, {"tracer": {"changed": 3}})


def test_a_reading_that_lets_a_mistake_through_says_so(labelled, monkeypatch):
    cls = type(ROSTER["tracer"])        # a clear team split that nobody's ratings show
    split = {"teams_up": ["alpha"], "teams_down": ["beta"], "ratings": 8, "follows_team_lines": True, "strength": "clear", "p_value": 0.03}
    monkeypatch.setattr(cls, "run", _inventing("rating_split", split, 0.95)(cls.run))
    out = evals.evidence_replay(labelled.store, labelled.cfg, labelled.platform)
    assert not out["passed"] and any("would now get a wrong verdict that skips review" in r for r in out["reasons"])


def test_a_fault_in_reading_the_figure_turns_the_replay_red(labelled, monkeypatch):
    read = reading.read
    monkeypatch.setattr(reading, "read", lambda *a, **k: replace(f := read(*a, **k), value=f.value and f.value * 10))
    out = evals.evidence_replay(labelled.store, labelled.cfg, labelled.platform)
    assert not out["passed"] and out["metrics"]["agents"]["figure"]["changed"] > 0


def test_an_accepted_reading_becomes_the_reference_and_needs_a_reason(labelled, monkeypatch):
    w, cls = labelled, type(ROSTER["reader"])
    monkeypatch.setattr(cls, "run", _blind(cls.run))
    labels = {i["item_id"]: i["label"] for i in w.store.select("eval_set")}
    with pytest.raises(ValueError):
        evals.accept_evidence(w.store, w.cfg, w.platform, ADMIN, "ok")
    assert evals.accept_evidence(w.store, w.cfg, w.platform, ADMIN, "The reader no longer posts this on purpose.") > 0
    assert evals.evidence_replay(w.store, w.cfg, w.platform)["passed"]
    assert {i["item_id"]: i["label"] for i in w.store.select("eval_set")} == labels
    assert w.store.select("activity_log", {"action": "eval.evidence_accepted"})[0]["actor"] == ADMIN


def test_the_reading_of_an_agent_that_crashed_is_not_accepted(labelled, monkeypatch):
    """Nothing is written, and the agent stays under the check: a blind one is still found afterwards."""
    w, cls = labelled, type(ROSTER["forensic"])
    before, run = w.store.select("eval_set"), cls.run
    monkeypatch.setattr(cls, "run", _crashing(run))
    with pytest.raises(ValueError, match="forensic on"):
        evals.accept_evidence(w.store, w.cfg, w.platform, ADMIN, "Forensic reworded its finding.")
    assert w.store.select("eval_set") == before and not w.store.select("activity_log", {"action": "eval.evidence_accepted"})
    monkeypatch.setattr(cls, "run", _blind(run))
    assert not evals.evidence_replay(w.store, w.cfg, w.platform)["passed"]
    evals.accept_evidence(w.store, w.cfg, w.platform, ADMIN, "Forensic is switched off for a while.")
    monkeypatch.setattr(cls, "run", run)
    assert not evals.evidence_replay(w.store, w.cfg, w.platform)["passed"]           # what it says again is a difference as well, until it is accepted


# ---- another rule set -----------------------------------------------------------------------------------------
def _switchable(monkeypatch):
    """What the rules engine will do once it reads the approved rule set."""
    monkeypatch.setattr(engine, "active_rules", lambda store: (setting(store, "rules.active", None) or {}).get("rules") or engine.load_rules())


def _waiting(store):
    return store.select("proposals", {"kind": "rule_set", "state": "proposed"})[0]


def test_a_rule_set_is_proposed_with_its_score_case_by_case(labelled):
    w = labelled
    assert learning.propose_rule_set(w.store, w.cfg, V2, ADMIN) == 1 and learning.propose_rule_set(w.store, w.cfg, V2, ADMIN) == 0
    p = _waiting(w.store)
    assert p["target"] == V2["version"] and p["change"]["rules"] == V2 and p["evidence"]["now"]["n"] == p["evidence"]["then"]["n"] == p["replay"]["cases"]
    for c in p["replay"]["changes"]:
        assert c["now"] != c["then"] or c["review_now"] != c["review"]
    with pytest.raises(ValueError):
        learning.propose_rule_set(w.store, w.cfg, engine.load_rules(), ADMIN)
    assert "rules" not in w.store.select("activity_log", {"action": "proposal.made"})[0]["detail"]["change"]


def test_a_build_that_cannot_switch_rules_says_so_and_changes_nothing(labelled, monkeypatch):
    w = labelled
    learning.propose_rule_set(w.store, w.cfg, V2, ADMIN)
    monkeypatch.setattr(engine, "active_rules", lambda store: engine.load_rules())
    monkeypatch.setattr(evals, "_judge_change", lambda *a: (True, ["passes for this test"]))
    with pytest.raises(ValueError, match="cannot switch rule sets yet"):
        learning.decide_proposal(w.store, w.cfg, _waiting(w.store)["proposal_id"], ADMIN, True, WHY)
    assert not setting(w.store, "rules.active", None) and not setting(w.store, "rules.sub_causes", None) and _waiting(w.store)


def test_an_admin_switches_the_rules_and_goes_back_the_same_way(labelled, monkeypatch):
    from board.schema import PROPOSED_SUB_CAUSES, active_sub_causes
    w = labelled
    _switchable(monkeypatch)
    old = engine.active_rules(w.store)["version"]
    learning.propose_rule_set(w.store, w.cfg, V2, ADMIN)
    refused = _waiting(w.store)["proposal_id"]
    with pytest.raises(ValueError):             # forty labels cannot show that it is safe
        learning.decide_proposal(w.store, w.cfg, refused, ADMIN, True, WHY)
    assert engine.active_rules(w.store)["version"] == old
    monkeypatch.setattr(evals, "_judge_change", lambda *a: (True, ["passes for this test"]))
    learning.decide_proposal(w.store, w.cfg, refused, ADMIN, True, WHY)
    assert engine.active_rules(w.store) == V2 and set(PROPOSED_SUB_CAUSES) <= set(active_sub_causes(w.store))
    monkeypatch.undo()
    _switchable(monkeypatch)
    assert learning.propose_rollback(w.store, w.cfg, ADMIN) == 1
    back = _waiting(w.store)
    assert back["change"]["to"] == old and back["change"]["back"] and "passed" in back["evidence"]
    learning.decide_proposal(w.store, w.cfg, back["proposal_id"], ADMIN, True, WHY)         # scored and shown, never refused
    assert engine.active_rules(w.store)["version"] == old and not set(PROPOSED_SUB_CAUSES) & set(active_sub_causes(w.store))
    assert [a["detail"]["kind"] for a in w.store.select("activity_log", {"action": "proposal.approved"})] == ["rule_set", "rule_set"]


def test_the_way_back_stays_open_however_often_it_is_used(store, cfg, monkeypatch):
    """Refused once, taken twice: a rule set may always be asked for again."""
    _switchable(monkeypatch)
    store.insert("eval_set", [_item(i) for i in range(80)])
    running = lambda: engine.active_rules(store)["version"]  # noqa: E731
    decide = lambda yes=True: learning.decide_proposal(store, cfg, _waiting(store)["proposal_id"], ADMIN, yes, WHY)  # noqa: E731
    old = running()
    assert learning.propose_rule_set(store, cfg, V2, ADMIN) == 1
    decide()
    assert learning.propose_rollback(store, cfg, ADMIN) == 1 and learning.propose_rollback(store, cfg, ADMIN) == 0      # one is waiting
    decide(False)
    for _ in range(3):
        for then in (old, V2["version"]):
            assert learning.propose_rollback(store, cfg, ADMIN) == 1
            decide()
            assert running() == then


def test_a_rule_set_refused_for_too_few_labels_can_come_back_and_does_not_block_the_way_back(store, cfg, monkeypatch):
    _switchable(monkeypatch)
    store.insert("eval_set", [_item(i) for i in range(20)])
    learning.propose_rule_set(store, cfg, V2, ADMIN)
    with pytest.raises(ValueError, match="more labels"):
        learning.decide_proposal(store, cfg, _waiting(store)["proposal_id"], ADMIN, True, WHY)
    learning.decide_proposal(store, cfg, _waiting(store)["proposal_id"], ADMIN, False, WHY)
    store.insert("eval_set", [_item(i) for i in range(20, 80)])
    assert learning.propose_rule_set(store, cfg, V2, ADMIN) == 1
    assert learning.decide_proposal(store, cfg, _waiting(store)["proposal_id"], ADMIN, True, WHY)["state"] == "approved"
    assert learning.propose_rule_set(store, cfg, engine.load_rules(), ADMIN) == 1 and learning.propose_rollback(store, cfg, ADMIN) == 1


def test_what_the_nightly_search_found_is_not_brought_back_after_a_decision(store):
    ask = lambda: learning._propose(store, "threshold", "review_confidence", {"from": 0.7, "to": 0.8}, {}, {})  # noqa: E731
    assert (ask(), ask()) == (1, 0)
    store.update("proposals", {"kind": "threshold"}, {"state": "rejected"})
    assert ask() == 0


def test_a_worse_reading_that_was_accepted_turns_the_next_night_red(labelled, monkeypatch):
    """Accepting is an admin's decision and is not refused for it. It hides nothing: the night compares with the runs accepted before."""
    w, cls = labelled, type(ROSTER["tracer"])
    assert evals.run(w.store, w.cfg, "before", "current", by="t")["passed"]
    split = {"teams_up": ["alpha"], "teams_down": ["beta"], "ratings": 8, "follows_team_lines": True, "strength": "clear", "p_value": 0.03}
    monkeypatch.setattr(cls, "run", _inventing("rating_split", split, 0.95)(cls.run))
    evals.accept_evidence(w.store, w.cfg, w.platform, ADMIN, "The split is meant to be found.")
    after = evals.run(w.store, w.cfg, "after", "current", by="t")
    assert not after["passed"] and any("that an accepted run got right are now wrong" in r or "now skip review" in r for r in after["reasons"]), after["reasons"]
