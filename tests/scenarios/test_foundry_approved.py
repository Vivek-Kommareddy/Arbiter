"""After an admin approved every newer sub-cause and the second rule set: these cases stop waiting for a person, so what gets
through is counted here. Invented data only."""
import pytest

from board.schema import active_sub_causes
from fixtures.foundry import families, harness
from fixtures.foundry.spec import Scenario, plant
from rules import engine
from tests.reading import DEEP

N = 100 if DEEP else 3
SINGLE = ("proposed_causes", "dropped_segment", "lost_context", "units", "two_definitions")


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
    assert sum(r.said.reviewed for _, r in found) <= 0.25 * len(found) + 2


@pytest.mark.parametrize("one", ["wrong_filter", "wrong_aggregation", "wrong_join_grain", "lost_context", "presentation_error"])
def test_one_name_approved_alone_lets_no_other_fault_through(one):
    for family in ("proposed_causes", "lost_context"):
        assert [(s.to_json(), r.said) for s, r in _worked(family, "approved:" + one) if not r.said.reviewed and r.outcome != "right"] == []
