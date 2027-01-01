"""A certified metric view and the table under it are one certified figure: a statement on either is right when it carries
what that side needs, and wrong when it does not. Twelve statements, read by hand against one view, and five views that hide something."""
import itertools
import random
import re
import sqlite3
from collections import Counter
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


def test_on_the_view_its_joins_are_its_own_business():
    got = compared(f"SELECT MEASURE(revenue) FROM {VIEW} WHERE {WHEN} AND area = 'north'", the_route())
    assert got["join"] == "same" and got["filter"] == "same"


def test_a_condition_on_a_joined_table_is_not_said_to_be_one_on_the_base():
    text = TEXT.replace("status = 'booked'", "customers.status = 'booked'").replace("  - {name: credit, expr: SUM(customers.credit)}\n", "")
    b = the_route(text).on_base
    assert "filters" in b.unknown and b.measure is None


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


# ---- cleared and accused against what the two statements return ------------------------------------------
FILTERS = ["status = 'booked'", "status IN ('booked')", "status <> 'open'", "NOT is_test", "is_deleted = 0", "status = 'booked' AND net_amount > 0", "region = 'north'", "region = 'south'", "region = 'north' AND status = 'booked'", "region IN ('north', 'south')", None]
ALSO = ["", "status = 'booked'", "status = 'open'", "status IN ('booked', 'open')", "status <> 'open'", "status <> 'booked'", "status IS NOT NULL", "region = 'south'", "is_test = 0", "is_deleted = 0"]
NAMES = [{}, {"status": "state"}, {"region": "zone", "status": "stage"}]          # what the view calls a column of the table, where it is not the same word


def rows():
    """Invented orders, four different tables of them: a difference between two statements shows in at least one."""
    out = []
    for seed in range(4):
        rng = random.Random(seed)
        out.append([(rng.choice(["2026-10-20", "2026-11-05", "2026-11-28", "2026-12-03"]), rng.choice(["north", "south"]), rng.choice(["booked", "open", "void"]), rng.randint(0, 1), rng.randint(0, 1), rng.randint(-50, 900))
                    for _ in range(120)])
    return out


TABLES = rows()
COLUMNS = ("order_date", "region", "status", "is_test", "is_deleted", "net_amount")


def figures(sql, own, names):
    """What a statement returns on each invented table. The view is its own condition over the table, under its own names."""
    shown = ", ".join(f"{c} AS {names.get(c, c)}" for c in COLUMNS)
    out = []
    for table in TABLES:
        db = sqlite3.connect(":memory:")
        db.execute(f"CREATE TABLE orders ({', '.join(COLUMNS)})")
        db.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?)", table)
        db.execute(f"CREATE VIEW revenue_view AS SELECT {shown} FROM orders" + (f" WHERE {own}" if own else ""))
        out.append(db.execute(sql.replace("main.finance.", "").replace("MEASURE(revenue)", "SUM(net_amount)")).fetchone()[0])
        db.close()
    return out


def renamed(text, names):
    return re.sub(r"\w+", lambda m: names.get(m[0], m[0]), text)


@pytest.mark.parametrize("own", FILTERS)
def test_what_is_cleared_is_right_and_what_is_accused_is_wrong(own):
    """Ten conditions a view may add by itself, or none, three ways it may name its columns, ten conditions a statement may carry, with and
    without the region that was asked for, on the view and on the table: 120 different statements for each view condition, run on invented rows."""
    told = Counter()
    for names in NAMES:
        area = names.get("region", "region")
        cfg = Config.load(overrides={"endpoints": {"verifier_metric_views": {"revenue": {"view": VIEW, "measure": "revenue", "time": "order_date", "segments": {area: ["north", "south"]}}}},
                                     "verify": {"certified_sources": {BASE: {"time": "order_date", "keys": ["order_id"]}}}})
        text = f"version: 0.1\nsource: {BASE}\n" + (f"filter: {own}\n" if own else "") + "dimensions:\n" + "".join(f"  - {{name: {names.get(c, c)}, expr: {c}}}\n" for c in COLUMNS[:-1]) + "measures:\n  - {name: revenue, expr: SUM(net_amount)}\n"
        route = certified.route(certified.read("What was revenue last month for north?", certified.metrics(cfg)), Interval(date(2026, 11, 1), date(2026, 12, 1)), [], certified.view(text), certified.sources(cfg))
        right = figures(f"SELECT MEASURE(revenue) FROM {VIEW} WHERE {BELOW} AND {area} = 'north'", own, names)
        for also, asked, on_view in itertools.product(ALSO, ("region = 'north'", ""), (True, False)):
            where = " AND ".join(x for x in (BELOW, asked, also) if x)
            sql = f"SELECT MEASURE(revenue) FROM {VIEW} WHERE {renamed(where, names)}" if on_view else f"SELECT SUM(net_amount) FROM {BASE} WHERE {where}"
            parts = sqldiff.compare(sqlshape.read(sql, "2026-12-10T08:00:00Z"), route, None, {})
            kind, same = sqldiff.headline([p for p in parts if p.part != "agent"]), figures(sql, own, names) == right
            told[kind if kind in ("none", "unclear") else "accused", same] += 1
            assert kind != "none" or same, f"cleared and wrong: {own} | {sql}"
            assert kind in ("none", "unclear") or not same, f"accused of {kind} and right: {own} | {sql}"
    assert told["none", True] or own == "region = 'south'", f"right statements are still cleared, unless the view contradicts the question: {told}"


@pytest.mark.parametrize("also, area, wrong", [("", "north", False), (" AND state = 'booked'", "north", False), (" AND state = 'open'", "north", True), (" AND customer_group = 'a'", "north", True), ("", None, False), ("", "south", True)])
def test_the_ontology_repeats_what_the_view_applies(also, area, wrong):
    """The certified definition states the view's own condition, by the table's word for it. A statement on the view needs not say it."""
    text = PLAIN.replace("  - {name: area, expr: region}\n", "  - {name: area, expr: region}\n  - {name: state, expr: status}\n  - {name: customer_group, expr: customer_group}\n")
    named = certified.certified({"certified_definitions": [{"id": "x", "source": VIEW, "measure": "revenue", "filters": {"status": "booked"}}]})
    r = the_route(text.replace("filter: status", "filter: region = 'north' AND status") if area is None else text, named=named)
    got = compared(f"SELECT MEASURE(revenue) FROM {VIEW} WHERE {WHEN}" + (f" AND area = '{area}'" if area else "") + also, r)
    assert (got["filter"] not in ("same", "cannot_tell")) == wrong and (wrong or got["filter"] == "same"), got


def test_two_words_for_one_column_that_disagree_leave_the_table_unknown():
    text = PLAIN.replace("  - {name: area, expr: region}\n", "  - {name: area, expr: region}\n  - {name: zone, expr: region}\n")
    named = certified.certified({"certified_definitions": [{"id": "x", "source": VIEW, "measure": "revenue", "filters": {"zone": "south"}}]})
    assert "filters" in the_route(text, named=named).on_base.unknown


@pytest.mark.parametrize("sql, sure", [(f"SELECT MEASURE(revenue) FROM {VIEW} WHERE {WHEN} AND area = 'north'", True), (f"SELECT SUM(net_amount) FROM {BASE} WHERE {BELOW} AND region = 'north' AND status = 'booked'", False)])
def test_a_join_written_another_way_is_the_views_own_business_and_unknown_below_it(sql, sure):
    text = PLAIN.replace("dimensions:", f"joins:\n  - name: customers\n    source: {CUSTOMERS}\n    on: source.customer_id = customers.customer_id\ndimensions:")
    assert compared(sql, the_route(text))["join"] == ("same" if sure else "cannot_tell")
