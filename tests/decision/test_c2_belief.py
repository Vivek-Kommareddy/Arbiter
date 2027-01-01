"""Belief: evidence counts once, what fits nothing counts for `unmodelled`, and one local case moves little."""
import itertools

import pytest

from core import reasoning

SQL = {"source": "wrong_source", "measure": "wrong_metric_definition", "window": "wrong_time_window", "agent": "wrong_agent"}


def f(agent, claim, **value):
    return {"agent": agent, "claim": claim, "value": value, "confidence": 0.9}


LOOKED = [f("lineage", "source_healthy"), f("reconciler", "skipped", reason="not_applicable")]


def believe(*findings, status="ok"):
    turn = {"status": status, "error": "permission denied" if status == "error" else None}
    return reasoning.Belief().update(reasoning.observe(list(findings), turn))


@pytest.mark.parametrize("kind,sub", SQL.items())
def test_a_cause_read_off_the_statement_leaves_belief_unchanged(kind, sub):
    board = [f("verifier", "answer_incorrect"), *LOOKED, f("forensic", "sql_diff", kind=kind, quality="exact")]
    before = believe(*board)
    for more in ({}, {"derived_from": "sql_forensics"}):
        assert believe(*board, f("diagnoser", "context_cause", sub_cause=sub, experiment="sql_forensics", **more)).p == before.p
    tested = believe(*board, f("diagnoser", "context_cause", sub_cause=sub, experiment="access_removed"))
    assert tested.p["ai_wrong:" + sub] > before.p["ai_wrong:" + sub], "a test of its own is new evidence"


def test_nothing_else_that_repeats_an_earlier_finding_counts():
    failed = [*LOOKED, f("forensic", "skipped", reason="not_applicable")]
    assert believe(*failed, f("diagnoser", "context_cause", sub_cause="access_gap", experiment="status"), status="error").p == believe(*failed, status="error").p
    board = [f("verifier", "answer_incorrect"), *LOOKED]
    base = believe(*board)
    for again in (f("hunter", "failure_region", tested=8, failed=8, failing_kinds=["rewording"]), f("sceptic", "sceptic_test", outcome="broke"), f("sceptic", "sceptic_test", outcome="survived")):
        assert believe(*board, again).p == base.p, again
    recheck = f("analyst", "deep_dive", hypothesis="ai_wrong:wrong_source", probe="recompute", outcome="supports", rank=1)
    dive = f("analyst", "deep_dive", hypothesis="ai_wrong:wrong_source", probe="compare_neighbor", outcome="supports", rank=1)
    assert believe(*board, dive, f("analyst", "context_cause", sub_cause="wrong_source", experiment="deep_dive")).p == believe(*board, dive).p
    assert believe(*board, recheck).p["ai_wrong:wrong_source"] <= base.p["ai_wrong:wrong_source"]


def test_evidence_that_suits_no_cause_raises_unmodelled():
    odd = [f("verifier", "answer_incorrect"), *LOOKED, f("forensic", "sql_diff", kind="none", quality="exact"), f("reconciler", "does_not_reconcile", side="verified"),
           f("diagnoser", "no_context_cause"), f("diagnoser", "intermittent"), f("repairer", "no_single_repair", tried=6)]
    seen = [believe(*odd[:n]).p["unmodelled"] for n in (1, 5, 6, 7, 8)]
    assert seen == sorted(seen) and seen[-1] > 5 * reasoning.PRIOR["unmodelled"]
    assert believe(f("verifier", "answer_incorrect"), *LOOKED, f("forensic", "sql_diff", kind="window", quality="exact")).p["unmodelled"] < 0.02, "a cause that explains it all leaves none for it"


# ---- priors ------------------------------------------------------------------------------------------
def prior(domain="finance", **counts):
    return reasoning.Belief({"prior": counts}, domain).prior


@pytest.mark.parametrize("h", reasoning.HYPOTHESES)
def test_one_local_case_moves_no_prior_by_five_points(h):
    for shared in ({}, {h: 200}, {"data_wrong": 40, "belief_wrong": 3}):
        whole = {**shared, h: shared.get(h, 0) + 1}
        before, after = prior(**{"*": shared}), prior(**{"*": whole, "finance": {h: 1}})
        assert before[h] <= after[h] < before[h] + 0.05 and all(abs(after[x] - before[x]) < 0.05 for x in before)


def test_a_prior_goes_from_the_design_table_to_the_workspace_to_the_area():
    lots = {"ai_wrong:wrong_source": 300}
    assert prior() == pytest.approx(reasoning.PRIOR)
    assert prior(**{"*": lots})["ai_wrong:wrong_source"] > 0.9, "an area with no history starts from the workspace's"
    mixed = prior(**{"*": {**lots, "data_wrong": 1}, "finance": {"data_wrong": 1}})
    assert mixed["ai_wrong:wrong_source"] > 0.85, "one case here does not erase three hundred elsewhere"
    own = prior(**{"*": {**lots, "data_wrong": 200}, "finance": {"data_wrong": 200}})
    assert own["data_wrong"] > 0.85, "two hundred do"
    alone = prior(**{"*": {"data_wrong": 10}, "finance": {"data_wrong": 10}})
    assert alone["data_wrong"] == pytest.approx((reasoning.PRIOR["data_wrong"] * 20 + 10) / 30), "an area's own cases count once, not again through the workspace"
    for counts in itertools.product(({}, {"data_wrong": 3}), ({}, {"data_wrong": 2})):
        assert sum(prior(**{"*": counts[0], "finance": counts[1]}).values()) == pytest.approx(1)


def test_the_repair_of_a_figure_that_is_another_definitions_own_says_nothing_more_whichever_came_first():
    board = [f("verifier", "answer_incorrect"), *LOOKED, f("forensic", "sql_diff", kind="measure", quality="exact")]
    repair = f("repairer", "minimal_repair", clause="measure", matches=True, alternatives=1)
    other = [f("reconciler", "definition_match", definition="b", matches=True, is_default=False), f("reconciler", "definition_match", definition="a", matches=False, is_default=True)]
    late = reasoning.Belief().update(reasoning.observe([*board, repair], {"status": "ok"}))
    assert late.ranked()[0][0] == "ai_wrong:wrong_metric_definition"
    late.update(reasoning.observe([*board, repair, *other], {"status": "ok"}))
    assert late.p == pytest.approx(believe(*board, repair, *other).p) and late.seen["repair"] == "untested"
    assert late.p["ai_wrong:wrong_metric_definition"] < believe(*board, repair).p["ai_wrong:wrong_metric_definition"]
