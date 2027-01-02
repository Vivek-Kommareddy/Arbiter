"""Forensic: what it says about each part of a statement, where tests/reading looks at the reading itself."""
import pytest

from agents.forensic.agent import Forensic
from core.platform import Asked
from tests.investigators.b1_desk import SQL, TABLE, desk, route, run


@pytest.mark.parametrize("listed,column", [({"region": ["West", "East"]}, "region"), ({"region": ["West"], "area": ["West"]}, None), ({"region": ["East"]}, None)])
def test_a_missing_segment_is_named_by_the_column_an_admin_listed_it_under(listed, column):
    """The route knows the segment and not its column. Two columns that hold the same word name neither."""
    path = route(filters={}, segment="West")
    found = run(Forensic(), desk(question="What was net revenue last month for West?", sql=SQL, path=path, said=Asked("What was net revenue last month for West?", "net_revenue", "last_month", "2026-03-01", "2026-04-01", "West"),
                                 config={"endpoints": {"verifier_metric_views": {"net_revenue": {"view": TABLE, "segments": listed}}}}))
    (part,) = [v for v in found["sql_part"] if v["part"] == "filter"]
    assert (part["outcome"], part["relation"], part.get("expected")) == ("different", "missing", column)


WEST, HALF, LATE = " AND o.region = 'west'", "o.order_date >= '2026-03-01' AND o.order_date < '2026-03-16'", "o.order_date >= '2026-03-16' AND o.order_date < '2026-04-01'"


@pytest.mark.parametrize("where,outcome", [
    (f"(({HALF}) OR ({LATE}))", "same"), (f"(({HALF}) OR ({LATE} AND o.status = 'late'))", "cannot_tell"),      # of the second half only some rows
    (f"(({HALF}) OR (o.order_date < '2026-03-10' AND o.order_date >= '2026-03-01' AND o.status = 'late'))", "cannot_tell"),
    (f"(({HALF}) OR ({LATE}) OR o.status = 'late')", "different")])                                              # late rows of every other day too
def test_a_period_that_holds_for_some_rows_only_is_neither_right_nor_wrong(where, outcome):
    """The days come to the ones that were asked for, and an OR says that some of them count only where something else holds."""
    found = run(Forensic(), desk(sql=f"SELECT SUM(o.net_amount) AS v FROM {TABLE} o WHERE {where}{WEST}", path=route(filters={"region": "west"}, segment="west")))
    assert [v["outcome"] for v in found["sql_part"] if v["part"] == "window"] == [outcome]
