"""The five investigators over drawn companies: what each says is held against what was planted. ARBITER_DEEP=1 draws ten times as many."""
from __future__ import annotations

import pytest

from agents.friday.agent import charter
from fixtures.foundry import families, harness
from tests.investigators import DEEP

MINE = ("verifier", "reconciler", "context_keeper", "access_steward", "tracer")
N = 60 if DEEP else 6
FAMILIES = ("right_answer", "units", "lost_context", "follow_up", "checker_wrong", "two_definitions", "row_filter", "raters_split", "figure_not_first", "outage")


@pytest.fixture(scope="module")
def drawn():
    """N cases of each family, each a different scenario: 60 by default, 600 at full size."""
    out = {f: [(s, harness.run(s, False, "current", keep=True)) for s in families.drawn(f, N)] for f in FAMILIES}
    assert len({s.signature() for rows in out.values() for s, _ in rows}) >= 0.95 * N * len(FAMILIES)
    return out


def said(result, agent) -> list[dict]:
    return result.detail["store"].select("findings", {"agent": agent})


def test_every_agent_keeps_to_its_charter_and_its_budget(drawn):
    for rows in drawn.values():
        for s, r in rows:
            for a in MINE:
                found, allowed = said(r, a), charter(a)
                assert {f["claim"] for f in found} <= set(allowed["claims"]), (a, s.to_json())
                assert sum(f["cost"] or 0 for f in found) <= allowed["max_cost"] + 1e-9, (a, s.to_json())


def test_a_right_answer_is_accused_of_nothing(drawn):
    for s, r in drawn["right_answer"]:
        claims = {f["claim"] for a in MINE for f in said(r, a)}
        if s.number == "european" and s.told == "full":       # this invented checker measures in dollars and the answer is written in euros: they do contradict each other
            assert [f["value"] for f in said(r, "verifier")] in ([{"factor": 1.0, "unit": "usd", "stated": "wrong"}], [f["value"] for f in said(r, "verifier") if f["claim"] == "answer_correct"])
            claims -= {"unit_or_scale_mismatch"}
        assert not claims & {"answer_incorrect", "unit_or_scale_mismatch", "context_lost", "context_overcarried", "definition_match"}, s.to_json()


def test_a_wrong_unit_is_never_called_a_wrong_number(drawn):
    claims = [{f["claim"] for f in said(r, "verifier")} for _, r in drawn["units"]]
    assert not any("answer_incorrect" in c for c in claims) and sum("unit_or_scale_mismatch" in c for c in claims) >= 0.8 * len(claims)


def test_a_wrong_check_accuses_no_right_answer(drawn):
    for s, r in drawn["checker_wrong"]:
        assert "answer_incorrect" not in {f["claim"] for f in said(r, "verifier")}, s.to_json()


def test_a_slip_of_the_conversation_is_named_for_the_slot_that_slipped(drawn):
    slots = {"segment": "segment", "over": "segment", "window": "window"}
    found = right = 0
    for s, r in drawn["lost_context"]:
        for f in said(r, "context_keeper"):
            if f["claim"] in ("context_lost", "context_overcarried"):
                found, right = found + 1, right + (f["value"]["slot"] == slots.get(s.how("context")))
    assert found >= 0.5 * N and right == found


def test_an_answer_by_another_definition_matches_exactly_that_one(drawn):
    for s, r in drawn["two_definitions"]:
        rows = [f["value"] for f in said(r, "reconciler") if f["claim"] == "definition_match"]
        assert rows and [v["is_default"] for v in rows if v["matches"]] == [False], s.to_json()


def test_a_limited_table_is_reported_and_no_open_one_is(drawn):
    for s, r in drawn["row_filter"]:
        assert "visibility_scoped" in {f["claim"] for f in said(r, "access_steward")}, s.to_json()
    for s, r in drawn["right_answer"]:
        assert "visibility_scoped" not in {f["claim"] for f in said(r, "access_steward")}, s.to_json()


def test_an_answer_that_states_one_figure_for_the_question_is_read(drawn):
    """The bar allows one in twenty to stay unclear. It was missed once without a test: the day a figure was read was taken for its period."""
    reasons = [f["value"].get("reason") for name in ("right_answer", "figure_not_first", "checker_wrong") for _, r in drawn[name] for f in said(r, "verifier")]
    assert sum(r in ("ambiguous_number", "shape") for r in reasons) <= max(1, 0.05 * len(reasons)), reasons
