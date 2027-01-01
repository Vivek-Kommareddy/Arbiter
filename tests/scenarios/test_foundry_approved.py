"""After an admin approved every newer sub-cause and the second rule set: these cases stop waiting for a person, so what gets
through is counted here. Invented data only."""
import pytest

from board.schema import active_sub_causes
from fixtures.foundry import families, harness, render, spec
from fixtures.foundry import platform as foundry
from fixtures.foundry.spec import Scenario, plant
from rules import engine
from tests.reading import DEEP

N = 100 if DEEP else 3
SINGLE = ("proposed_causes", "dropped_segment", "lost_context", "units")


def _worked(family, rules):
    return [(s, harness.run(s, False, rules)) for s in families.drawn(family, N)]


def test_the_mode_is_what_an_admins_approval_writes():
    one = Scenario(faults=plant("unit:thousands"))
    for rules, names, version in (("approved", {"presentation_error", "lost_context", "wrong_filter"}, "challenger"), ("approved:wrong_filter", {"wrong_filter"}, "challenger"), ("current", set(), "rules")):
        store = harness.run(one, False, rules, keep=True).detail["store"]
        assert names <= set(active_sub_causes(store)) and ("presentation_error" in active_sub_causes(store)) == ("presentation_error" in names)
        assert engine.active_rules(store)["version"] == engine.load_rules(engine.RULES_PATH.with_name(version + ".yaml"))["version"]


@pytest.mark.parametrize("family", SINGLE)
def test_one_fault_with_an_approved_name_is_named_right_and_mostly_without_a_person(family):
    found = _worked(family, "approved")
    assert [(s.to_json(), r.said) for s, r in found if not r.said.reviewed and r.outcome != "right"] == []
    assert sum(r.said.reviewed for _, r in found) <= max(1, 0.25 * len(found))


@pytest.mark.parametrize("one", ["wrong_filter", "wrong_aggregation", "wrong_join_grain", "lost_context", "presentation_error"])
def test_one_name_approved_alone_lets_no_other_fault_through(one):
    for family in ("proposed_causes", "lost_context"):
        assert [(s.to_json(), r.said) for s, r in _worked(family, "approved:" + one) if not r.said.reviewed and r.outcome != "right"] == []


# ---- what the generator never says, and people do ------------------------------------------------------
@pytest.mark.parametrize("rules", ["current", "approved"])
@pytest.mark.parametrize("text", ["And for {}?", "And for {}? I need it today", "And for {}? The board meets on 3 March", "And {}? you told me 5M last month", "And for {}, in the period you asked about before?"])
def test_a_follow_up_that_leaves_the_period_to_the_turn_before_is_never_called_a_wrong_period(text, rules, monkeypatch):
    """The turn before asked about last month for another region. This one names a region, and some other time or none; the SQL has lost the period, or
    has another: nobody here can say where that came from."""
    begin = foundry.ScenarioPlatform.__init__

    def init(self, cfg, store, s):
        begin(self, cfg, store, s)
        before = foundry.replace(self.intent, value="c")
        self.issued[foundry.norm(self.text)] = self.intent
        self.earlier, self.spoken = (self.issue(before, "what_was"), before), text.format(self.c.segment("region", self.intent.value))
        self.issued[foundry.norm(self.spoken)] = self.intent
    monkeypatch.setattr(foundry.ScenarioPlatform, "__init__", init)
    for how in ("missing", "previous"):
        r = harness.run(Scenario(faults=plant("window:" + how), conversation="follow_up", segment="region", window="last_month", remark="direction"), False, rules)
        assert r.said.reviewed or how == "missing" and r.said.primary == "ai_wrong/lost_context", (how, r.said, r.reasons)


@pytest.mark.parametrize("scale, by", [(" (in 1000s)", 1e3), (" grand", 1e3), (" zorks", 1e3), (" in units of 1,000 dollars", 1e3), (" mlrd.", 1e9), (" Tsd.", 1e3)])
def test_a_right_answer_in_a_scale_nobody_here_knows_is_not_called_wrong_without_a_person(scale, by, monkeypatch):
    monkeypatch.setitem(render.SENTENCES, "odd", lambda big, name, when, where, v: f"{big}{where} {when} was {float(v.replace(',', '')) / by:,.9f}{scale}.")
    monkeypatch.setitem(spec.MORE, "wording", ("odd",))
    for company in range(2):
        r = harness.run(Scenario(wording="odd", number="decimals", told="full", company=company, scale=2), False, "approved")
        assert r.outcome != "wrong" and not r.said.primary.startswith("ai_wrong") or r.said.reviewed, (r.said, r.detail["answer"])


@pytest.mark.parametrize("raters", ["alone", "agree"])
def test_another_teams_column_taken_by_mistake_and_meant_look_the_same_so_a_person_looks(raters):
    for fault in ("measure:neighbour", "definition:other"):
        for metric in ("net_amount", "avg_amount"):
            for rules in ("v2", "approved"):
                assert harness.run(Scenario(faults=plant(fault), definitions=2, metric=metric, raters=raters), False, rules).said.reviewed


def test_a_brief_on_two_definitions_from_a_broken_table_waits_for_a_person():
    for how in ("units_changed:half", "duplicates:most", "partial:half"):
        assert harness.run(Scenario(faults=plant("definition:other", how), definitions=2), False, "approved").said.reviewed
