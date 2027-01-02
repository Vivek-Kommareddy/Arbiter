"""The invented platform runs every recompute the real one does: lists in a filter, empty fields, the smallest and the largest."""
from datetime import date

import pytest

from core.platform import Interval, RecomputeSpec
from fixtures.foundry.harness import base
from fixtures.foundry.platform import ScenarioPlatform
from fixtures.foundry.spec import Scenario


@pytest.fixture(params=[0, 5, 11])
def asked(request):
    p = ScenarioPlatform(base(), None, Scenario(company=request.param, scale=1))
    col, c = p.c.col, p.c

    def ask(aggregate, measure="amount", **filters):
        spec = RecomputeSpec(c.table["certified"], "*" if measure == "*" else col[measure], aggregate,
                             Interval(date(2025, 3, 1), date(2026, 3, 1)), {col[k]: v for k, v in filters.items()})
        return p.recompute(spec)
    return ask, c


def test_a_list_in_a_filter_is_the_sum_of_its_values(asked):
    ask, c = asked
    for column, names in (("region", list(c.regions.values())), ("status", list(c.status.values())), ("tier", list(c.tiers.values()))):
        one = [ask("count", "*", **{column: n}).value for n in names]
        assert all(one) and ask("count", "*", **{column: names}).value == sum(one)
        assert ask("count", "*", **{column: names[:2]}).value == ask("count", "*", **{column: tuple(names[1::-1])}).value == one[0] + one[1]
        assert ask("count", "*", **{column: [names[1]]}).value == one[1] and ask("count", "*", **{column: [names[1], names[1]]}).value == one[1]
        assert ask("count", "*", **{column: None}).value == 0            # no row leaves these fields empty


def test_the_smallest_and_the_largest_are_figures_of_one_row(asked):
    ask, c = asked
    for column in ("amount", "gross"):
        low, mean, high = (ask(a, column).value for a in ("min", "avg", "max"))
        assert low < mean < high
        each = [ask("max", column, region=r).value for r in c.regions.values()]
        assert max(each) == high and min(ask("min", column, region=r).value for r in c.regions.values()) == low
    assert 1 <= ask("min", "units").value <= ask("max", "units").value < 1000


def test_what_the_company_does_not_have_is_no_route_and_never_a_crash(asked):
    ask, c = asked
    for got in (ask("sum", region="Nowhere"), ask("sum", region=[c.regions["a"], "Nowhere"]), ask("sum", region=[]), ask("sum", region=[None]), ask("sum", region={"a": 1}), ask("sum", region=7), ask("max", "region"), ask("measure"), ask("median"),
                ask("sum", customer_id=[1, 2])):
        assert got.value is None and got.reason == "no_route"


def test_a_rate_is_still_asked_for_by_its_own_name(asked):
    ask, c = asked
    assert 0 < ask("rate", "status").value < 100 and ask("rate", "status", region=list(c.regions.values())).value == ask("rate", "status").value
