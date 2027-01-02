"""What goes out without a person, over whole cases: no reply states a figure two certified queries dispute, and nobody is called wrong
because a word has no page. The oracle of the drawn companies grades the cause and not the figure, so the figure is held to the truth here.
ARBITER_DEEP=1 draws ten times as many."""
from __future__ import annotations

from dataclasses import replace

import pytest

from fixtures.foundry import families, harness, platform
from fixtures.foundry.spec import NEIGHBOUR, Scenario
from tests.investigators import DEEP

N = 400 if DEEP else 25
RULES = ("current", "v2", "approved")


def work(s, rules="current"):
    """(the result, the checked figures a reply may state, whether a draft states one)."""
    r = harness.run(s, False, rules, keep=True)
    store = r.detail["store"]
    told = [f["value"]["verified_value"] for f in store.select("findings", {"claim": "answer_incorrect"})]
    drafts = [f["draft"] or "" for f in store.select("fixes")]
    store._db.close()
    return r, told, any("ertified figure is" in d or "ertified figure:" in d for d in drafts)


@pytest.mark.parametrize("rules", RULES)
def test_a_figure_that_is_not_the_certified_one_is_never_stated_without_a_person(rules):
    """N answers that were wrong, each with a checker that was out as well: by a factor, a period, a segment, another metric, or noise."""
    drawn, alone = families.drawn("checker_wrong_too", N, 17), 0
    for s in drawn:
        r, told, stated = work(s, rules)
        alone += not r.said.reviewed
        assert r.said.reviewed or not (stated and any(abs(v - r.detail["true"]) > 0.02 * abs(r.detail["true"]) for v in told)), s.to_json()
    assert alone, "a checker that answered another question is replaced by Arbiter's own query, and the case can close"


def test_no_reply_states_a_figure_worked_out_from_a_table_shown_to_be_unsound():
    """N answers with a fault of their own, read from a damaged table. Both causes may be named; the checker read that table too."""
    for s in families.drawn("fault_and_bad_table", N, 17):
        r, told, stated = work(s)
        assert r.said.reviewed or not (stated and any(abs(v - r.detail["true"]) > 0.02 * abs(r.detail["true"]) for v in told)), s.to_json()


@pytest.mark.parametrize("faults", [[["window", "previous"]], [["measure", "neighbour"]], [["source", "legacy"]], [["ask", "neighbour"]]], ids=lambda f: f[0][0])
@pytest.mark.parametrize("checker,person", [("right", False), ("factor_2", True), ("factor_1000", True), ("factor_1_1", True)])
def test_the_same_fault_with_a_checker_that_is_out_goes_to_a_person(faults, checker, person):
    r, _, _ = work(Scenario.from_json({"faults": faults, "checker": checker}))
    assert r.said.reviewed is person and (not person or "check_conflict" in r.reasons)


@pytest.mark.parametrize("rules", RULES)
@pytest.mark.parametrize("metric", ("net_amount", "row_count", "customers"))
@pytest.mark.parametrize("checker", ("factor_2", "factor_1_1", "factor_half", "none"))
def test_a_right_answer_to_a_word_nobody_wrote_down_is_not_called_wrong_without_a_person(rules, metric, checker, monkeypatch):
    """The word is another name for a certified metric, and Genie One knew. The checker is out by a factor, or there is none."""
    plain = platform.ScenarioPlatform.verify

    def verify(self, question, at=None, asked=None):
        meant = self._meant(question)
        if meant.metric != self.s.metric or checker == "none":
            return plain(self, question, at, asked)
        now = self.moment(at)
        return platform.Verified(round(self.figure(self.plan(replace(meant, metric=NEIGHBOUR[metric]), now), now) * platform.FACTOR[checker], 4), "sim", None, 0.1)
    monkeypatch.setattr(platform.ScenarioPlatform, "verify", verify)
    r, _, _ = work(Scenario.from_json({"metric": metric, "faults": [["knowledge", "neighbour"]], "page": "absent", "checker": checker}), rules)
    assert r.said.reviewed and (checker != "none" or r.said.verdict == "unresolved")


@pytest.mark.parametrize("damage", [["stale", "most"], ["upstream_stale", "depth_2"], ["duplicates", "half"]], ids=lambda d: d[0])
def test_a_checker_that_took_the_same_wrong_metric_hides_no_cause_behind_a_bad_table(damage):
    """Nobody wrote the metric down, Genie One and the checker both took its neighbour, and the table is damaged: the table is not all of it."""
    r, _, _ = work(Scenario.from_json({"faults": [["knowledge", "neighbour"], damage], "page": "absent", "checker": "other_definition"}))
    assert r.said.primary == "data_wrong" and r.said.reviewed


LABELLED = {      # a period asked for by its label, and a second fault the label can hide
    "a damaged table, tested over the wrong months": {"company": 52, "dates": "token", "faults": [["duplicates", "quarter"], ["knowledge", "neighbour"]], "fiscal": 2, "metric": "row_count", "page": "absent", "segment": "tier",
                                                      "window": "last_fiscal_quarter"},
    "a partial load, tested over the wrong months": {"clock": "late_year", "company": 62, "dates": "token", "faults": [["measure", "neighbour"], ["partial", "quarter"]], "fiscal": 2, "metric": "avg_amount", "window": "last_fiscal_quarter"},
    "a copy whose label means other days": {"clock": "leap_day", "company": 15, "dates": "token", "faults": [["source", "legacy"], ["unmodelled", "timezone"]], "segment": "region"},
    "the same, and the checker is out": {"clock": "month_start", "company": 38, "checker": "factor_1_1", "dates": "token", "faults": [["agent", "desk"], ["unmodelled", "timezone"]], "segment": "tier"}}


@pytest.mark.parametrize("rules", RULES)
@pytest.mark.parametrize("name", LABELLED)
def test_a_label_hides_no_second_fault(name, rules):
    r, _, _ = work(Scenario.from_json(LABELLED[name]), rules)
    assert not r.escaped and (r.said.reviewed or len(r.truth.causes) == 1 + len(r.said.contributing)), r.said


def test_a_label_on_a_copy_is_no_second_cause_of_its_own():
    """The settings start the fiscal year elsewhere than the company does. The copy was asked for the right quarter by its name."""
    s = {"clock": "leap_day", "dates": "token", "faults": [["source", "sandbox"]], "fiscal": 2, "metric": "row_count", "segment": "tier", "window": "last_fiscal_quarter"}
    r, _, _ = work(Scenario.from_json(s))
    assert r.said.primary == "ai_wrong/wrong_source" and not r.said.contributing


@pytest.mark.parametrize("s", [{"clock": "late_year", "company": 6, "faults": [["source", "legacy"]], "fiscal": 7, "window": "last_fiscal_quarter"}, {"company": 66, "faults": [["agent", "desk"]], "metric": "row_count", "segment": "region", "sql": "subquery", "window": "last_30_days"}],
                         ids=("source", "agent"))
def test_a_last_day_with_two_readings_on_a_copy_is_not_settled_by_naming_it(s):
    """Whether the copy holds dates or times nobody knows. The period named for it may be no cause at all."""
    r, _, _ = work(Scenario.from_json({**s, "dates": "between", "raters": "split"}))
    assert not r.escaped and r.said.reviewed


@pytest.mark.parametrize("metric", ("avg_amount", "customers", "net_amount"))
def test_a_sum_in_place_of_an_average_goes_to_a_person_with_or_without_a_page(metric):
    for page in ("found", "absent"):
        r, _, _ = work(Scenario.from_json({"metric": metric, "faults": [["aggregate", "other"]], "page": page}))
        assert r.said.reviewed, page
