"""The belief over causes: what the board settles, how evidence moves the belief, and what earlier cases are worth."""
import itertools
import math
import random

import pytest

from board.schema import CORE_SUB_CAUSES, PROPOSED_SUB_CAUSES, SUB_CAUSES
from core import reasoning as r
from core.reasoning import Belief, HYPOTHESES, LIKELIHOOD, observe


def f(claim, agent="reader", confidence=0.9, **value):
    return {"claim": claim, "agent": agent, "confidence": confidence, "value": value}


def near(a, b, by=1e-9):
    return abs(a - b) <= by


# ---- what the board settles ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("status, error, said", [("ok", None, "ok"), (None, None, "ok"), ("SUCCESS", "", "ok"), ("succeeded", None, "ok"), ("completed", None, "ok"), ("failed", "Permission missing on table", "failed_access"), ("failed", "access DENIED", "failed_access"), ("error", "not authorized", "failed_access"),
                                                 ("error", "403 Forbidden", "failed_access"), ("error", "no privilege", "failed_access"), ("failed", "timeout", "failed_other"), ("failed", None, "failed_other"), ("cancelled", "", "failed_other")])
def test_how_the_turn_ended(status, error, said):
    assert observe([], {"status": status, "error": error}) == {"status": said} and observe([], None) == {}


SETTLED = {
    "context": [([f("context_lost")], "lost"), ([f("context_overcarried")], "overcarried"), ([f("ambiguous_slot")], "ambiguous"), ([f("resolved_request")], "clear"), ([f("resolved_request"), f("ambiguous_slot"), f("context_lost")], "lost"), ([f("resolved_request"), f("ambiguous_slot")], "ambiguous"), ([f("note")], None)],
    "visibility": [([f("visibility_scoped")], "scoped"), ([f("visibility_full")], "full"), ([f("visibility_unknown")], "unknown"), ([f("visibility_full"), f("visibility_scoped")], "scoped"), ([], None)],
    "verifier": [([f("answer_incorrect")], "incorrect"), ([f("answer_correct")], "correct"), ([f("answer_unverifiable")], "unverifiable"), ([], None)],
    "units": [([f("unit_or_scale_mismatch")], "scale"), ([f("answer_correct", unit="usd")], "none"), ([f("answer_incorrect", unit="usd")], "none"), ([f("answer_correct")], None), ([f("answer_correct", unit="usd"), f("unit_or_scale_mismatch")], "scale")],
    "forensic": [([f("sql_diff", "forensic", kind="source")], "source"), ([f("sql_diff", "forensic", kind="segment")], "filter"), ([f("sql_diff", "forensic", kind="extra_filter")], "filter"), ([f("sql_diff", "forensic", kind="missing_filter")], "filter"), ([f("sql_diff", "forensic", kind="fan_out")], "join"), ([f("sql_diff", "forensic", kind="grain")], "join"),
                 ([f("sql_diff", "forensic", kind="partial_rows")], "unclear"), ([f("sql_diff", "forensic", kind="window")], "window"), ([f("sql_diff", "forensic", kind="something new")], "none"), ([f("sql_diff", "forensic", kind=None)], "none"), ([f("sql_unavailable", "forensic")], "unavailable"), ([f("note", "forensic")], "unavailable"), ([f("could_not_check", "forensic")], None)],
    "cause": [([f("context_cause", "diagnoser", sub_cause="wrong_source")], "cause:wrong_source"), ([f("note", "diagnoser")], "none"), ([f("could_not_check", "diagnoser")], None), ([f("context_cause", "diagnoser", sub_cause="wrong_source", derived_from="sql_forensics")], None), ([f("context_cause", "diagnoser", sub_cause="wrong_source", experiment="deep_dive")], None),
              ([f("context_cause", "diagnoser", sub_cause="wrong_source", experiment="ablation")], "cause:wrong_source"), ([f("context_cause", "diagnoser", 0.9, sub_cause="wrong_source"), f("context_cause", "diagnoser", 0.5, sub_cause="tool_error")], "cause:wrong_source"), ([f("context_cause", "diagnoser", 0.5, sub_cause="wrong_source"), f("context_cause", "diagnoser", 0.9, sub_cause="tool_error")], "cause:tool_error"),
              ([f("context_cause", "diagnoser", 0.5, sub_cause="wrong_source"), f("context_cause", "diagnoser", 0.5, sub_cause="tool_error")], "cause:tool_error"), ([f("context_cause", "diagnoser", sub_cause="no such cause")], "none"), ([f("context_cause", "forensic", sub_cause="wrong_source")], None)],
    "variation": [([f("intermittent", "diagnoser")], "intermittent"), ([f("experiment", "diagnoser", name="rate_comparison")], "steady"), ([f("experiment", "diagnoser", name="ablation")], None), ([f("intermittent", "diagnoser"), f("experiment", "diagnoser", name="rate_comparison")], "intermittent")],
    "source": [([f("source_unhealthy", "lineage")], "unhealthy"), ([f("source_healthy", "lineage")], "healthy"), ([f("source_healthy", "lineage"), f("source_unhealthy", "lineage")], "unhealthy"), ([f("source_unknown", "lineage", reason="no_log")], "unknown"), ([f("source_unknown", "lineage", reason="unreachable")], None), ([f("source_unknown", "lineage", reason="no_access")], None),
               ([f("skipped", "lineage", reason="not_applicable")], "unknown"), ([f("skipped", "lineage", reason="budget")], None), ([f("note", "diagnoser")], "unknown"), ([f("note", "diagnoser"), f("note", "repairer")], None)],
    "definitions": [([f("dual_definition", "reconciler")], "dual"), ([f("note", "reconciler")], "single"), ([f("could_not_check", "reconciler")], None), ([f("note", "diagnoser")], "single"), ([f("note", "diagnoser"), f("note", "lineage")], None)],
    "definition": [([f("definition_match", matches=True, is_default=False)], "other"), ([f("definition_match", matches=True, is_default=True)], "default_or_none"), ([f("definition_match", matches=False, is_default=False)], "default_or_none"), ([f("definition_match", matches=True, is_default=False), f("definition_match", matches=True, is_default=True)], "default_or_none"),
                   ([f("definition_match", matches=True, is_default=False), f("definition_match", matches=False, is_default=True)], "other"), ([], None)],
    "reconcile": [([f("does_not_reconcile", side="verified")], "check_side"), ([f("does_not_reconcile", side="answer")], "answer_side"), ([f("does_not_reconcile", side="answer"), f("does_not_reconcile", side="verified")], "untested"), ([f("reconciles")], "holds"), ([f("reconciles"), f("does_not_reconcile", side="answer")], "answer_side"), ([], None)],
    "repair": [([f("minimal_repair", clause="window", matches=True)], "supports:window"), ([f("minimal_repair", clause="window", matches=False)], None), ([f("minimal_repair", clause="window", matches=True, alternatives=1)], "supports:window"), ([f("minimal_repair", clause="window", matches=True, alternatives=2)], None),
               ([f("minimal_repair", clause="window", matches=True), f("minimal_repair", clause="filter", matches=True)], None), ([f("no_single_repair")], "none_match"), ([f("no_single_repair"), f("minimal_repair", clause="window", matches=True)], "supports:window"), ([f("no_single_repair"), f("minimal_repair", clause="window", matches=True), f("minimal_repair", clause="filter", matches=True)], None)],
    "expectation": [([f("stated_expectation", direction="higher")], "stated"), ([f("stated_expectation", direction="lower")], "stated"), ([f("stated_expectation", direction="different")], "stated"), ([f("stated_expectation", direction="none")], "none"), ([f("could_not_check", "reader")], None), ([f("note", "tracer")], None)],
    "split": [([f("rating_split", "tracer", follows_team_lines=True)], "team_lines"), ([f("rating_split", "tracer", follows_team_lines=False)], "none"), ([f("note", "tracer")], "none"), ([f("rating_split", "other")], "none"), ([f("could_not_check", "tracer")], None)],
    "region": [([f("failure_region", failed=0, tested=8)], "clean"), ([f("failure_region", failed=2, tested=8)], "narrow"), ([f("failure_region", failed=3, tested=8)], "narrow"), ([f("failure_region", failed=4, tested=10)], "wide"), ([f("failure_region", failed=3, tested=7)], "wide"), ([f("failure_region", failed=2, tested=2)], "narrow"), ([f("failure_region", failed=1)], "narrow"),
               ([f("failure_region", failed=4, tested=4, failing_kinds=["rewording"])], None), ([f("failure_region", failed=4, tested=4, failing_kinds=["rewording", "region"])], "wide"), ([f("failure_region", tested=4)], "clean")],
    "deep": [([f("deep_dive", outcome="supports", hypothesis="data_wrong")], "supports:data_wrong"), ([f("deep_dive", outcome="refutes", hypothesis="data_wrong")], "inconclusive"), ([f("deep_dive", outcome="supports", hypothesis="data_wrong", probe="recompute")], None), ([f("deep_dive", outcome="supports", hypothesis="unmodelled")], None),
             ([f("deep_dive", outcome="supports", hypothesis="data_wrong", rank=2), f("deep_dive", outcome="supports", hypothesis="belief_wrong", rank=1)], "supports:belief_wrong"), ([f("deep_dive", outcome="supports", hypothesis="data_wrong"), f("deep_dive", outcome="supports", hypothesis="belief_wrong", rank=8)], "supports:belief_wrong"),
             ([f("deep_dive", outcome="supports", hypothesis="data_wrong"), f("deep_dive", outcome="refutes", hypothesis="belief_wrong")], "supports:data_wrong")]}


@pytest.mark.parametrize("variable, findings, outcome", [(v, board, out) for v, rows in SETTLED.items() for board, out in rows])
def test_what_a_board_settles(variable, findings, outcome):
    got = observe(findings).get(variable)
    assert got == outcome and (got is None or got in LIKELIHOOD[variable])


def test_every_variable_and_every_agent_is_covered_here():
    assert set(SETTLED) | {"status"} == set(LIKELIHOOD) and {v for e in r.EXPERIMENTS.values() for v in e["variables"]} | {"status"} == set(LIKELIHOOD)


# ---- the table -----------------------------------------------------------------------------------------------------------------
def test_every_column_of_the_table_is_a_distribution():
    for v, outcomes in LIKELIHOOD.items():
        for h in HYPOTHESES:
            assert near(sum(t[h] for t in outcomes.values()), 1), (v, h)
            assert all(0 < t[h] < 1 for t in outcomes.values())
    assert near(sum(Belief().prior.values()), 1) and set(Belief().prior) == set(HYPOTHESES) and len(HYPOTHESES) == len(SUB_CAUSES) + 5


POINTS = [("status", "failed_access", "access_gap"), ("status", "failed_other", "tool_error"), ("context", "lost", "lost_context"), ("context", "overcarried", "lost_context"), ("context", "ambiguous", "should_have_asked"), ("units", "scale", "presentation_error"), ("forensic", "source", "wrong_source"), ("forensic", "measure", "wrong_metric_definition"),
          ("forensic", "window", "wrong_time_window"), ("forensic", "agent", "wrong_agent"), ("forensic", "aggregate", "wrong_aggregation"), ("forensic", "filter", "wrong_filter"), ("forensic", "join", "wrong_join_grain"), ("source", "unhealthy", "data_wrong"), ("definitions", "dual", "org_disagrees"), ("definition", "other", "org_disagrees"), ("expectation", "stated", "belief_wrong"),
          ("split", "team_lines", "org_disagrees"), ("variation", "intermittent", "unmodelled"), ("visibility", "scoped", "no_fault"), *(("repair", f"supports:{c}", s) for c, s in r.REPAIRS.items()), *(("cause", f"cause:{s}", s) for s in SUB_CAUSES), *(("deep", f"supports:{h}", h) for h in HYPOTHESES if h != "unmodelled")]


@pytest.mark.parametrize("variable, outcome, cause", POINTS)
def test_an_outcome_speaks_for_its_own_cause_more_than_for_any_other(variable, outcome, cause):
    cause = cause if cause in HYPOTHESES else f"ai_wrong:{cause}"
    row = LIKELIHOOD[variable][outcome]
    assert max(row, key=row.get) == cause
    b = Belief()
    assert b.with_more({variable: outcome}).p[cause] > 1.5 * b.p[cause]
    for other in [o for o, t in LIKELIHOOD[variable].items() if max(t, key=t.get) != cause]:
        assert b.with_more({variable: outcome}).p[cause] > b.with_more({variable: other}).p[cause]


def test_what_is_not_known_moves_little():
    b = Belief()
    for variable, outcome in (("visibility", "unknown"), ("visibility", "full"), ("context", "clear"), ("expectation", "none"), ("split", "none"), ("variation", "steady"), ("definition", "default_or_none"), ("units", "none"), ("status", "ok")):
        after = b.with_more({variable: outcome})
        assert max(after.p[h] - b.p[h] for h in HYPOTHESES) < 0.06, (variable, outcome)
    assert b.with_more({"visibility": "unknown"}).ranked()[0][0] == b.ranked()[0][0]


def test_a_wrong_answer_is_the_fault_of_the_assistant_and_a_right_one_is_not():
    share = lambda b: sum(p for h, p in b.p.items() if h.startswith("ai_wrong"))  # noqa: E731
    b = Belief()
    assert share(b.with_more({"verifier": "incorrect"})) > 0.9 > share(b) > 0.4 > share(b.with_more({"verifier": "correct"}))
    assert share(b.with_more({"verifier": "incorrect"})) > share(b.with_more({"verifier": "unverifiable"}))
    both = b.with_more({"verifier": "correct", "source": "unhealthy"})
    assert both.ranked()[0][0] == "data_wrong" and both.ranked()[0][1] > 0.7


# ---- evidence ----------------------------------------------------------------------------------------------------------------------
def drawn(rng, n=5):
    return {v: rng.choice(sorted(LIKELIHOOD[v])) for v in rng.sample(sorted(LIKELIHOOD), n)}


@pytest.mark.parametrize("seed", range(8))
def test_evidence_counts_once_and_in_any_order(seed):
    rng = random.Random(seed)
    said = drawn(rng)
    whole = Belief().update(said)
    assert near(sum(whole.p.values()), 1) and whole.seen == said
    for order in itertools.islice(itertools.permutations(said.items()), 0, 120, 17):
        b = Belief()
        for v, o in order:
            b.update({v: o}).update({v: o, "no such variable": "x"})
        assert all(near(b.p[h], whole.p[h]) for h in HYPOTHESES) and b.seen == said
    # by Bayes' rule, worked out in logarithms: the odds of two causes change by the ratio of their likelihoods
    a, z = rng.sample(HYPOTHESES, 2)
    moved = sum(math.log(whole.likelihood(v, o, a) / whole.likelihood(v, o, z)) for v, o in said.items())
    assert near(math.log(whole.p[a] / whole.p[z]) - math.log(whole.prior[a] / whole.prior[z]), moved, 1e-6)
    # an agent that ran again is believed, and what it said before is forgotten
    v = rng.choice(sorted(said))
    other = rng.choice(sorted(set(LIKELIHOOD[v]) - {said[v]}))
    again, fresh = Belief().update(said).update({v: other}), Belief().update({**said, v: other})
    assert all(near(again.p[h], fresh.p[h]) for h in HYPOTHESES) and again.seen == fresh.seen


def test_asking_what_if_changes_nothing():
    b = Belief().update({"verifier": "incorrect"})
    p, seen = dict(b.p), dict(b.seen)
    more = b.with_more({"forensic": "source"})
    assert b.p == p and b.seen == seen and more.seen == {"verifier": "incorrect", "forensic": "source"} and more.ranked()[0][0] == "ai_wrong:wrong_source"
    assert [x for _, x in more.ranked()] == sorted(more.p.values(), reverse=True)


def test_entropy_is_in_bits():
    b = Belief()
    assert near(b.entropy({"a": 0.5, "b": 0.5}), 1) and near(b.entropy({"a": 0.25, "b": 0.25, "c": 0.25, "d": 0.25}), 2) and b.entropy({"a": 1.0, "b": 0.0}) == 0 and near(b.entropy(), b.entropy(b.p))


@pytest.mark.parametrize("agent", [a for a, e in r.EXPERIMENTS.items() if len(e["variables"]) == 1])
def test_the_gain_of_an_experiment_is_what_its_outcome_and_the_cause_have_in_common(agent):
    b = Belief()
    v = r.EXPERIMENTS[agent]["variables"][0]
    h = lambda ps: -sum(p * math.log2(p) for p in ps if p > 0)  # noqa: E731
    # worked out from the joint table: the uncertainty of cause and outcome together, less that of the outcome alone
    joint = [[b.p[c] * b.likelihood(v, o, c) for c in HYPOTHESES] for o in LIKELIHOOD[v]]
    left = h(x for row in joint for x in row) - h(map(sum, joint))
    assert near(b.gain(agent), max(0, h(b.p.values()) - left), 1e-3) and b.gain(agent) >= 0
    assert b.with_more({v: next(iter(LIKELIHOOD[v]))}).gain(agent) == 0.0


def test_what_an_experiment_could_still_tell():
    b = Belief()
    assert b.gain("sceptic") == 0.0 and b.gain("verifier") > b.gain("access_steward") and b.gain("verifier") > 0.2
    assert b.with_more({"units": "none"}).gain("verifier") == 0.0, "an agent runs once"
    sure = Belief()
    sure.p = {h: 1.0 if h == "data_wrong" else 0.0 for h in HYPOTHESES}
    assert all(sure.gain(a) == 0.0 for a in r.EXPERIMENTS)
    for agent in r.EXPERIMENTS:
        assert 0 <= b.gain(agent) <= b.entropy()


def test_which_outcome_and_which_agent_tell_two_causes_apart():
    b = Belief().update({"verifier": "incorrect", "forensic": "source", "expectation": "none"})
    variable, outcome, odds = b.separates("ai_wrong:wrong_filter", "ai_wrong:wrong_source")
    assert (variable, outcome) == ("forensic", "source") and near(odds, math.log2(b.likelihood("forensic", "source", "ai_wrong:wrong_source") / b.likelihood("forensic", "source", "ai_wrong:wrong_filter")), 1e-3) and odds > 4
    assert Belief().separates("data_wrong", "belief_wrong") is None
    assert Belief().would_separate("no_fault", "data_wrong") == "lineage" and Belief().update({"source": "unknown"}).would_separate("no_fault", "data_wrong") != "lineage"
    assert Belief().would_separate("ai_wrong:wrong_filter", "ai_wrong:wrong_source", agents=["reader", "tracer"]) is None and Belief().would_separate("no_fault", "data_wrong", agents=[]) is None
    assert Belief().would_separate("ai_wrong:wrong_filter", "ai_wrong:wrong_source", agents=["forensic"]) == "forensic" and Belief().would_separate("data_wrong", "data_wrong") is None
    assert Belief().would_separate("ai_wrong:tool_error", "ai_wrong:access_gap", agents=["lineage"]) is None


# ---- what was learned -----------------------------------------------------------------------------------------------------------------
def test_twenty_cases_weigh_as_much_as_what_is_known_from_further_away():
    base = Belief().prior
    for n in (1, 20, 60):
        b = Belief({"prior": {"*": {"data_wrong": n}}})
        assert near(b.prior["data_wrong"], (20 * base["data_wrong"] + n) / (20 + n)) and near(sum(b.prior.values()), 1) and near(b.prior["belief_wrong"] / b.prior["no_fault"], base["belief_wrong"] / base["no_fault"])
    here = Belief({"prior": {"*": {"data_wrong": 20}, "sales": {"data_wrong": 20}}}, "sales")
    assert near(here.prior["data_wrong"], (base["data_wrong"] + 1) / 2), "a case of this area is counted once, and not again as one from elsewhere"
    away = Belief({"prior": {"*": {"data_wrong": 20}, "sales": {"data_wrong": 20}}}, "crm")
    assert near(away.prior["data_wrong"], here.prior["data_wrong"])
    two = Belief({"prior": {"*": {"data_wrong": 20, "belief_wrong": 20}, "sales": {"belief_wrong": 20}}}, "sales")
    shared = (base["belief_wrong"]) / 2
    assert near(two.prior["belief_wrong"], (shared + 1) / 2) and two.prior["belief_wrong"] > two.prior["data_wrong"]
    for domain in ("*", None, "", "nowhere"):
        assert near(Belief({"prior": {"*": {"data_wrong": 20}}}, domain).prior["data_wrong"], (base["data_wrong"] + 1) / 2)


def test_twelve_cases_weigh_as_much_as_the_table():
    b0 = Belief()
    table = b0.likelihood("verifier", "correct", "data_wrong")
    b = Belief({"likelihood": {"verifier": {"correct": {"data_wrong": 12}}}})
    assert near(b.likelihood("verifier", "correct", "data_wrong"), (table + 1) / 2) and near(b.likelihood("verifier", "incorrect", "data_wrong"), b0.likelihood("verifier", "incorrect", "data_wrong") / 2)
    assert b.likelihood("verifier", "correct", "no_fault") == b0.likelihood("verifier", "correct", "no_fault") and b.likelihood("source", "healthy", "data_wrong") == b0.likelihood("source", "healthy", "data_wrong")
    split = Belief({"likelihood": {"verifier": {"correct": {"data_wrong": 6}, "incorrect": {"data_wrong": 6}}}})
    assert near(split.likelihood("verifier", "correct", "data_wrong"), (table + 0.5) / 2)
    flood = Belief({"likelihood": {"verifier": {"correct": {"data_wrong": 10**6}}}})
    assert flood.likelihood("verifier", "correct", "data_wrong") == 1 - r.EPS and flood.likelihood("verifier", "incorrect", "data_wrong") == r.EPS and 0 < r.EPS < 0.1, "nothing is ever impossible"
    assert b0.likelihood("verifier", "never heard", "data_wrong") == r.EPS


# ---- names -----------------------------------------------------------------------------------------------------------------------------
def test_a_cause_and_a_verdict_are_two_names_of_one_thing():
    for h in HYPOTHESES:
        v, sub = r.verdict_of(h)
        assert r.hypothesis_of(v, sub) == ("no_fault" if h == "unmodelled" else h) and (sub in SUB_CAUSES or sub is None)
    assert r.hypothesis_of("ai_wrong", "something else") == r.hypothesis_of("ai_wrong", None) == "ai_wrong:missing_knowledge" and r.verdict_of("no_fault") == r.verdict_of("unmodelled") == ("unresolved", None)
    assert set(CORE_SUB_CAUSES) | set(PROPOSED_SUB_CAUSES) == set(SUB_CAUSES)
