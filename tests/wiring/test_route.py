"""A certified metric view and the table under it are one certified figure: a statement on either is right when it carries
what that side needs, and wrong when it does not. Twelve statements, read by hand against one view, and five views that hide something."""
from datetime import date

import pytest

from core import certified, sqldiff, sqlshape
from core.config import Config
from core.platform import Interval

VIEW, BASE, CUSTOMERS = "main.finance.revenue_view", "main.finance.orders", "main.finance.customers"
CFG = Config.load(overrides={"endpoints": {"verifier_metric_views": {"revenue": {"view": VIEW, "measure": "revenue", "time": "booked_on", "segments": {"area": ["north", "south"]}}}},
                             "verify": {"certified_sources": {BASE: {"time": "order_date", "keys": ["order_id"]}, CUSTOMERS: {"keys": ["customer_id"]}}}})
TEXT = f"""version: 0.1
source: {BASE}
filter: status = 'booked'
joins:
  - name: customers
    source: {CUSTOMERS}
    using: [customer_id]
dimensions:
  - {{name: booked_on, expr: order_date}}
  - {{name: area, expr: region}}
  - {{name: month, expr: "date_trunc('month', order_date)"}}
measures:
  - {{name: revenue, expr: SUM(net_amount)}}
  - {{name: per_order, expr: SUM(net_amount) / COUNT(1)}}
  - {{name: credit, expr: SUM(customers.credit)}}
"""
WHEN = "booked_on >= '2026-11-01' AND booked_on < '2026-12-01'"
BELOW = "order_date >= '2026-11-01' AND order_date < '2026-12-01'"


def the_route(text=TEXT, question="What was revenue last month for north?", named=()):
    s = certified.read(question, certified.metrics(CFG))
    return certified.route(s, Interval(date(2026, 11, 1), date(2026, 12, 1)), list(named), certified.view(text), certified.sources(CFG))


def compared(sql, route):
    parts = sqldiff.compare(sqlshape.read(sql, "2026-12-10T08:00:00Z"), route, None, {})
    return {p.part: p.outcome if p.outcome != "different" else p.relation for p in sorted(parts, key=lambda p: p.outcome == "different")}


def test_the_route_says_everything_it_knows():
    r = the_route()
    assert (r.source, r.measure, r.aggregate, r.time_column, r.base) == (VIEW, "revenue", "measure", "booked_on", BASE)
    assert r.filters == {"area": "north"} and r.unknown == ["agent"], "the view applies its own condition by itself"
    assert r.joins == [{"table": CUSTOMERS, "keys": ["customer_id"], "on": ["customer_id"], "kind": "left"}]
    assert r.unique_keys == {BASE: ["order_id"], CUSTOMERS: ["customer_id"]}
    b = the_route(PLAIN).on_base
    assert (b.source, b.measure, b.aggregate, b.time_column, b.filters, b.unknown) == (BASE, "net_amount", "sum", "order_date", {"status": "booked", "region": "north"}, ["agent"])


PLAIN = TEXT.replace("  - {name: credit, expr: SUM(customers.credit)}\n", "").replace(f"joins:\n  - name: customers\n    source: {CUSTOMERS}\n    using: [customer_id]\n", "")


@pytest.mark.parametrize("sql, wrong", [
    # on the view
    (f"SELECT MEASURE(revenue) FROM {VIEW} WHERE {WHEN} AND area = 'north'", {}),
    (f"SELECT MEASURE(revenue) FROM {VIEW} WHERE {WHEN}", {"filter": "missing"}),
    (f"SELECT MEASURE(revenue) FROM {VIEW} WHERE {WHEN} AND area = 'south'", {"filter": "other"}),
    (f"SELECT MEASURE(per_order) FROM {VIEW} WHERE {WHEN} AND area = 'north'", {"measure": "other"}),
    (f"SELECT MEASURE(revenue) FROM {VIEW} WHERE booked_on >= '2026-10-01' AND booked_on < '2026-11-01' AND area = 'north'", {"window": "earlier"}),
    # on the table under it
    (f"SELECT SUM(net_amount) FROM {BASE} WHERE {BELOW} AND region = 'north' AND status = 'booked'", {}),
    (f"SELECT SUM(net_amount) FROM {BASE} WHERE {BELOW} AND region = 'north'", {"filter": "missing"}),
    (f"SELECT SUM(net_amount) FROM {BASE} WHERE {BELOW} AND status = 'booked'", {"filter": "missing"}),
    (f"SELECT SUM(net_amount) FROM {BASE} WHERE {BELOW} AND region = 'north' AND status = 'open'", {"filter": "other"}),
    (f"SELECT SUM(gross_amount) FROM {BASE} WHERE {BELOW} AND region = 'north' AND status = 'booked'", {"measure": "other"}),
    (f"SELECT AVG(net_amount) FROM {BASE} WHERE {BELOW} AND region = 'north' AND status = 'booked'", {"aggregate": "other"}),
    # on something else
    (f"SELECT SUM(net_amount) FROM main.sales.bookings WHERE {BELOW} AND region = 'north' AND status = 'booked'", {"source": "other"}),
])
def test_each_side_needs_what_it_needs(sql, wrong):
    got = compared(sql, the_route(PLAIN))
    assert {k: v for k, v in got.items() if v not in ("same", "cannot_tell")}.keys() == wrong.keys(), got
    if not wrong:
        assert {k: got[k] for k in ("source", "measure", "aggregate", "window", "filter", "join")} == dict.fromkeys(("source", "measure", "aggregate", "window", "filter", "join"), "same")


@pytest.mark.parametrize("change", [("SUM(net_amount)}", "SUM(net_amount) - SUM(refund)}"), ("expr: region", "expr: upper(region)"), ("expr: order_date", "expr: cast(ts as date)"),
                                    ("status = 'booked'", "status <> 'open'"), ("  - {name: area, expr: region}\n", "")])
def test_what_the_view_hides_accuses_nobody(change):
    """The view computes one part in a way this does not read. A right statement on the table is not called wrong for that part."""
    assert change[0] in PLAIN
    route = the_route(PLAIN.replace(*change, 1))
    got = compared(f"SELECT SUM(net_amount) FROM {BASE} WHERE {BELOW} AND region = 'north' AND status = 'booked'", route)
    assert set(got.values()) <= {"same", "cannot_tell"} and "cannot_tell" in got.values(), got


def test_a_measure_on_a_joined_table_is_not_said_to_be_a_column_of_the_base():
    b = the_route().on_base
    assert b.measure is None and {"measure", "aggregate", "filters"} <= set(b.unknown)


def test_a_view_that_could_not_be_read_leaves_the_base_out():
    r = the_route("not a view")
    assert (r.base, r.on_base, r.time_column) == (None, None, "booked_on") and "joins" in r.unknown
    got = compared(f"SELECT MEASURE(revenue) FROM {VIEW} WHERE {WHEN} AND area = 'north'", r)
    assert "source" in got and got["source"] == "same" and set(got.values()) <= {"same", "cannot_tell"}


def test_the_ontology_may_name_the_date_column():
    d = certified.certified({"certified_definitions": [{"id": "x", "source": VIEW, "measure": "revenue", "time_column": "shipped_on"}]})
    assert the_route(PLAIN, named=d).time_column is None, "it contradicts the configuration, so neither is taken"
    assert certified.certified({"definitions": [{"id": "x", "time_column": "a; b"}]})[0]["time_column"] is None
