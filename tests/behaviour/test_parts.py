"""Single parts of a comparison, on readings made by hand: what the reader could not tell must never become a difference."""
from datetime import date

import pytest

from core import sqldiff, sqlshape
from core.sqlshape import NONE, Filter, QueryShape, Value
from tests.behaviour.test_compared import AT, CUSTOMERS, IN_NOV, LINES, ORDERS, TODAY, route, statement, told

AMOUNT, OTHER = ("col", "amount"), "main.hr.staff"
NOV = ((1793491200000000, 1796083200000000),)
DAY = 86_400_000_000


def value(**more) -> Value:
    """The certified statement as the reader gives it, with what is different about it."""
    return Value(**{"owner": 1, "refs": {1: ORDERS}, "tables": [ORDERS], "aggregate": "sum", "measure": AMOUNT, "period": (NOV,), "filters": [west()], "pinned": {(1, "region")}, "dated_by": 1, "dated_on": "order_date", **more})


def west(ref=1, column="region", op="in", values=("west",), any_case=False) -> Filter:
    return Filter(ref, column, op, frozenset(values), any_case)


def parts(*alts, r=None, shape=None, more=(), **kw) -> dict:
    """{part: [(outcome, relation, why)]} of what is not the same, for one figure with these readings, or for more figures."""
    out: dict = {}
    for p in sqldiff.compare(shape or QueryShape("exact", values=[list(alts), *more], today=TODAY), r or route(), **kw):
        if p.part != "agent" and p.outcome != "same":
            out.setdefault(p.part, []).append((p.outcome, p.relation, p.why))
    return out


OPEN = lambda why, relation="none": [("cannot_tell", relation, why)]  # noqa: E731


def test_nothing_that_was_read_by_hand_differs():
    assert parts(value()) == {} == parts(value(), more=[[value()]])


def test_a_statement_that_could_not_be_read_says_nothing_of_any_part():
    for shape in (QueryShape("unreadable", values=[[value()]]), QueryShape("exact", values=[])):
        got = sqldiff.compare(shape, route())
        assert [p.part for p in got] == list(sqldiff.PARTS) and {(p.outcome, p.why) for p in got[:-1]} == {("cannot_tell", "not_read")} and sqldiff.headline(got) == "unclear"
    nothing = value(tables=[], refs={}, filters=[], unknown={"window": "x_first"})
    got = sqldiff.compare(QueryShape("exact", values=[[nothing]]), route())
    assert [p.part for p in got] == list(sqldiff.PARTS) and {p.why for p in got[:-1]} == {"x_first"} and {p.why for p in sqldiff.compare(QueryShape("exact", values=[[value(tables=[], refs={}, filters=[])]]), route())[:-1]} == {"not_read"}
    assert parts(value(tables=[]))["source"] == OPEN("not_read") and "window" not in parts(value(tables=[])), "one of the two is missing, and the rest still counts"


def test_a_part_that_was_not_read_is_open_and_the_others_are_judged():
    for name, part in (("source", "source"), ("measure", "measure"), ("aggregate", "aggregate"), ("window", "window"), ("filter", "filter"), ("rows", "rows"), ("grain", "grain")):
        got = parts(value(unknown={name: "odd"}))
        assert got.pop(part) == OPEN("odd") and not any(o == "different" for v in got.values() for o, _, _ in v) and got.keys() <= {"measure"}, name
    assert parts(value(unknown={"join": "odd"})) == {"join": OPEN("odd")} and parts(value(unknown={"join": "odd"}, refs={1: ORDERS, 2: OTHER}))["join"] == OPEN("odd", "fan_out_possible")
    assert parts(value(aggregate=None)) == {"aggregate": OPEN("no_aggregate")} and parts(value(unknown={"measure": "rounded"})) == {"measure": OPEN("rounded")} and parts(value(measure=("col", "tax"), unknown={"measure": "rounded"}))["measure"] == [("different", "other", None)]


# ---- one of several tables ------------------------------------------------------------------------------------------------
def test_an_unqualified_column_is_the_source_s_when_the_route_says_so():
    both = {1: ORDERS, 2: CUSTOMERS}
    edges = [((1, "customer_id", True), (2, "customer_id", True))]
    here, there = value(refs=both, edges=edges), value(refs=both, edges=edges, tables=[CUSTOMERS], owner=2, filters=[])
    assert parts(here, there) == {} == parts(there, here)
    tax = lambda v: Value(**{**v.__dict__, "measure": ("col", "tax")})  # noqa: E731
    assert parts(tax(here), tax(there))["source"] == OPEN("several_figures"), "the route says nothing of this column"
    rate = lambda v: Value(**{**v.__dict__, "measure": ("col", "tax"), "aggregate": "rate"})  # noqa: E731
    assert "source" not in parts(rate(here), rate(there))
    far = value(refs=both, edges=edges, tables=["main.sales.orders", CUSTOMERS])
    assert parts(far, there)["source"] == OPEN("certified_join"), "a figure from both tables is no reading of the source alone"


def test_whose_rows_a_count_over_a_join_counts():
    r = route(measure="*", aggregate="count", filters={}, segment=None, joins=[{"table": CUSTOMERS, "keys": ["customer_id"], "optional": True}])
    both = {"refs": {1: ORDERS, 2: CUSTOMERS}, "edges": [((1, "customer_id", True), (2, "customer_id", True))], "measure": NONE, "aggregate": "count", "filters": []}
    mine, theirs = value(**both), value(**{**both, "owner": 2, "tables": [CUSTOMERS]})
    left = lambda how, a=mine, b=theirs: sqldiff.counted_from([a, b], route(joins=[{"table": CUSTOMERS, **how}], unique_keys={}))  # noqa: E731
    assert left({"optional": True}) == [mine] == left({"kind": "many_to_one"}) and left({}) == [mine, theirs] == left({"kind": "left"}) and parts(mine, theirs, r=r) == {}
    keyed = route(unique_keys={CUSTOMERS: ["customer_id"]}, joins=[CUSTOMERS])
    assert sqldiff.counted_from([mine, theirs], keyed) == [mine] and sqldiff.counted_from([mine, theirs], route(unique_keys=None, joins=[CUSTOMERS])) == [mine, theirs]
    assert sqldiff.counted_from([mine, theirs], route(joins=[], unique_keys={CUSTOMERS: ["customer_id"]})) == [mine, theirs], "the route does not join it"
    named = [value(**{**v.__dict__, "measure": AMOUNT, "aggregate": a}) for v in (mine, theirs) for a in ("count",)]
    assert left({"optional": True}, *named) == named and left({"optional": True}, *[value(**{**v.__dict__, "aggregate": "rate"}) for v in named])[0].owner == 1
    assert left({"optional": True}, theirs, theirs) == [theirs, theirs] and left({"optional": True}, mine, mine) == [mine, mine] and left({"optional": True}, value(**{**both, "tables": []}), theirs)[0].tables == []


# ---- the source and the measure ---------------------------------------------------------------------------------------------
def test_the_first_table_that_is_not_the_certified_one_is_named():
    def found(tables, **r):
        return [(p.outcome, p.relation, p.found) for p in sqldiff.compare(QueryShape("exact", values=[[value(tables=tables)]]), route(**r)) if p.part == "source"][0]
    assert found([ORDERS]) == ("same", "none", ORDERS) and found([OTHER]) == ("different", "other", OTHER) and found([ORDERS, OTHER]) == ("different", "extra", OTHER) and found([LINES, OTHER]) == ("different", "other", LINES)
    assert found([ORDERS, CUSTOMERS]) == ("cannot_tell", "none", CUSTOMERS) and found([ORDERS, CUSTOMERS], joins=[CUSTOMERS])[0] == "cannot_tell" and found([ORDERS, CUSTOMERS], joins=None) == ("different", "extra", CUSTOMERS)
    assert parts(value(), r=route(source=None))["source"] == OPEN("not_known") == parts(value(), r=route(unknown=["source"]))["source"]


@pytest.mark.parametrize("divisor, shown, why", [(1, None, None), (1000, "per_1000", None), (10**12, "per_1000000000000", None), (100, "per_100", "scaled"), (2, "per_2", "scaled")])
def test_a_total_shown_in_thousands(divisor, shown, why):
    p = next(p for p in sqldiff.compare(QueryShape("exact", values=[[value(divisor=divisor)]]), route()) if p.part == "measure")
    assert (p.shown_as, p.outcome, p.why) == (shown, "cannot_tell" if why else "same", why)
    from fractions import Fraction
    p = next(p for p in sqldiff.compare(QueryShape("exact", values=[[value(divisor=Fraction(1, 100))]]), route()) if p.part == "measure")
    assert p.shown_as == "times_100" and p.outcome == "cannot_tell"


def test_how_a_measure_is_named_in_a_finding():
    def both(v, **r):
        p = next(p for p in sqldiff.compare(QueryShape("exact", values=[[v]]), route(**r)) if p.part == "measure")
        return p.expected, p.found
    assert both(value()) == ("amount", "amount") and both(value(measure=NONE, aggregate="count"), measure=None, aggregate="count") == ("all_rows", "all_rows") and both(value(measure=("fn", "-", AMOUNT, ("col", "tax")))) == ("amount", "expression")
    assert both(value(), measure=None) == (None, "amount") and both(value(), measure="amount", unknown=["measure"]) == ("amount", "amount")
    assert parts(value(), r=route(measure=None))["measure"] == OPEN("not_known") == parts(value(measure=NONE, aggregate="count"), r=route(measure=None, aggregate="count", unknown=["measure"]))["measure"]


# ---- the period that may be held by something else ----------------------------------------------------------------------------
LAST_YEAR = ((NOV[0][0] - 365 * DAY, NOV[0][0]),)
WIDE = ((NOV[0][0] - 400 * DAY, NOV[0][1]),)


@pytest.mark.parametrize("v, moved", [
    (value(period=(WIDE,)), False), (value(period=(WIDE,), filters=[west(), west(column="is_last_month", values=(True,))]), True), (value(period=(LAST_YEAR,), filters=[west(), west(column="is_last_month", values=(True,))]), True),
    (value(period=(WIDE,), filters=[west(), west(column="status", values=("open",))]), True), (value(period=(LAST_YEAR,), filters=[west(), west(column="status", values=("open",))]), False),
    (value(period=(WIDE,), rows={"limit": 5000}), True), (value(period=(WIDE,), rows={"qualify": True}), True), (value(period=(WIDE,), rows={"having": True}), True), (value(period=(WIDE,), rows={"distinct": True}), False),
    (value(period=(WIDE,), refs={1: ORDERS, 2: OTHER}, edges=[((1, "a", True), (2, "a", True))]), True), (value(period=(WIDE,), refs={1: ORDERS, 2: OTHER}, edges=[((1, "a", True), (2, "a", True))], optional={2}), False),
    (value(period=(WIDE,), refs={1: ORDERS, 2: CUSTOMERS}, edges=[((1, "customer_id", True), (2, "customer_id", True))]), False), (value(period=(WIDE,), refs={1: ORDERS, 2: OTHER}, dated_by=2), False),
    (value(period=(WIDE, LAST_YEAR), filters=[west(), west(column="status", values=("open",))]), False)])
def test_a_period_that_lets_in_too_much_is_open_while_something_else_may_hold_it(v, moved):
    got = parts(v)
    if moved:
        assert got["window"] == OPEN("may_be_in_a_condition") and not any(o == "different" for o, _, _ in got.get("filter", []))
    else:
        assert got["window"][0][0] == "different"


@pytest.mark.parametrize("f, loose, may", [(west(column="other", op="other", values=()), [west(column="is_last_month", values=(True,))], True), (west(column="other", op="other", values=()), [west()], False), (west(column="other", op="other", values=()), [west(column="is_last_month", op="other", values=())], False),
                                          (west(column="months_ago", op="other", values=()), [west()], True), (west(), [west(column="is_last_month", values=(True,))], False), (west(column="code", values=("2026-11",)), [], True), (west(column="code", op="other", values=("2026-11",)), [], True)])
def test_a_condition_made_of_several_is_asked_about_each(f, loose, may):
    assert sqldiff._timely(f, value(loose=loose)) is may


def test_a_period_that_an_or_lets_rows_past():
    short = ((NOV[0][0], NOV[0][1] - 5 * DAY),)
    got = parts(value(mixed=True))
    assert got["window"] == OPEN("mixed") and got["filter"] == OPEN("mixed_conditions") and parts(value(mixed=True, period=(short,)))["window"] == OPEN("mixed")
    assert parts(value(mixed=True, period=(WIDE,)))["window"] == [("different", "wider", None)] and parts(value(mixed=True, period=(WIDE,), loose=[west(column="is_last_month", values=(True,))]))["window"] == OPEN("may_be_in_a_condition")
    hours = ((NOV[0][0] + 6 * 3_600_000_000, NOV[0][1]),)
    assert parts(value(period=(hours,)))["window"] == OPEN("part_of_a_day") and parts(value(period=(((NOV[0][0] + DAY, NOV[0][1]),),)))["window"] == [("different", "off_by_one_day", None)]
    assert parts(value(period=(NOV, ((NOV[0][0] + DAY, NOV[0][1]),))))["window"] == OPEN("date_or_timestamp") and parts(value(period=(WIDE, LAST_YEAR)))["window"] == [("different", "other", None)]


# ---- two values that may be one --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("a, b, same", [("west", "west", True), (5, 5.0, True), (5, 6, False), (True, True, True), (True, 1, None), (True, "true", None), (5, "5", None), ("West", "WEST", None), ("north-east", "North East", None), ("west", "western", None), ("007", "7", None), ("007", "8", False), ("12", "123", False), ("", "west", None), ("--", "west", None),
                                        ("us", "germany", None), ("ab", "xyz", None), ("deu", "germany", None), ("deu", "fra", False), ("bcbs", "blue cross blue shield", None), ("bcbs", "united health", False), ("abcde", "a1b1c1d1e1", None), ("abcdef", "a1b1c1d1e1f1", False), ("North America", "Americas - North", None), ("of all the", "the best of it", None),
                                        ("plan ab one", "ab twofold xy", False), ("canceled", "cancelled", None), ("abcdefgh", "abcdefxy", False), ("abxdefghij", "abcdefghyj", None), ("west", "east", False), ("open", "closed", False)])
def test_two_values_that_may_be_one_value_spelled_two_ways(a, b, same):
    assert sqldiff._same(a, b) is same is sqldiff._same(b, a)


def test_conditions_against_the_values_the_certified_figure_keeps():
    held = lambda f, *wanted: sqldiff._held(f, list(wanted))  # noqa: E731
    assert held(west(op=">", values=(5,)), 5) == ("cannot_tell", "none") == held(west(op="like"), "west") and held(west(values=("west", "east")), "west") == ("different", "wider") and held(west(), "west", "east") == ("different", "narrower") and held(west(values=("north",)), "east", "west") == ("different", "other")
    assert held(west(op="not in"), "west") == ("different", "negated") and held(west(op="not in"), "east") == ("cannot_tell", "none") and held(west(values=("WEST",)), "west") == ("cannot_tell", "none") and held(west(values=("WEST",), any_case=True), "west") == ("same", "none") and held(west(values=("east",), any_case=True), "west") == ("different", "other")


# ---- a segment without a column ----------------------------------------------------------------------------------------------------
def segment(*filters, **more):
    got = parts(value(filters=list(filters), **more), r=route(filters={}, segment="west"))
    return got.get("filter")


def test_the_condition_most_like_the_segment_stands_for_it():
    assert segment(west()) == OPEN("segment_column_not_stated") and segment(west(values=("east",))) == [("different", "other", "segment")] == segment(west(values=("east",)), west(column="n", op=">", values=(5,)))[:1]
    assert segment(west(values=("west", "east"))) == [("different", "wider", "segment")] and segment(west(op="not in")) == [("different", "negated", "segment")] and segment(west(values=("WEST",))) == OPEN("segment")
    assert segment(west(column="plan", values=("ppo",)), west()) == [*OPEN("segment_column_not_stated"), ("different", "extra", None)]
    assert segment(west(column="n", values=(5,))) == OPEN("segment") and segment(west(values=("east",)), west(column="plan", values=("silver",)))[0] == ("different", "missing", "segment")
    assert segment(west(column="n", op="notnull", values=())) == [("different", "missing", "segment"), *OPEN("may_change_nothing")]


def test_a_segment_may_hide_in_what_was_not_compared():
    for op in ("other", "notother", "like", "notlike", "semi", "anti"):
        assert segment(west(column="c", op=op, values=()))[0] == ("cannot_tell", "none", "condition_not_compared"), op
    joined = {"refs": {1: ORDERS, 2: OTHER}, "edges": [((1, "a", True), (2, "a", True))]}
    assert segment(**joined) == OPEN("condition_not_compared") and segment(**joined, optional={2}) == [("different", "missing", "segment")] and segment(**{**joined, "refs": {1: ORDERS, 2: CUSTOMERS}}) == [("different", "missing", "segment")]


def test_conditions_nobody_asked_for():
    extra = lambda f, **r: parts(value(filters=[west(), f]), r=route(**r)).get("filter")  # noqa: E731
    found = lambda f: [p.found for p in sqldiff.compare(QueryShape("exact", values=[[value(filters=[west(), f])]]), route()) if p.part == "filter"][1]  # noqa: E731
    assert extra(west(column="plan", values=("ppo",))) == [("different", "extra", None)] and found(west(column="plan")) == "plan" and found(west(column="")) is None and found(west(column="", op="semi", values=())) is None and found(west(column="x", op="like")) == "x"
    for op in ("notnull", "semi", "like"):
        assert extra(west(column="plan", op=op, values=())) == OPEN("may_change_nothing")
    assert extra(west(column="period_id", values=(5,)))[0][0] == "cannot_tell" and extra(west(column="period_end", op="null", values=())) == [("different", "extra", None)]
    assert extra(west(op="notnull", column="amount", values=())) is None and extra(west(op="notnull", column="order_date", values=())) is None and extra(west(op="not in", column="amount", values=(0,))) is None, "these change nothing"
    assert extra(west(op="not in", column="amount", values=(5,))) == [("different", "extra", None)] == extra(west(op="in", column="amount", values=(0,))) and extra(west(op="notnull", column="amount", values=(5,))) == OPEN("may_change_nothing")
    assert sqldiff._harmless(west(ref=2, op="notnull", column="amount", values=()), value()) is False and sqldiff._harmless(west(op="not in", column="amount", values=(0,)), value(aggregate="avg")) is False
    for more in ({"mixed": True}, {"period": ()}, {"dated_by": 2}, {"dated_on": "ship_date"}):
        assert sqldiff._harmless(west(op="notnull", column="order_date", values=()), value(**more)) is False, more


@pytest.mark.parametrize("column, op, version", [("is_current", "in", True), ("status", "in", False), ("valid_to", "null", True), ("end_date", "null", True), ("removed_at", "null", True), ("term_end", "null", True), ("valid_to", "in", True), ("end_date", "in", False), ("region", "null", False), ("to_region", "null", False)])
def test_a_condition_that_picks_the_current_version(column, op, version):
    assert sqldiff._version(west(ref=2, column=column, op=op, values=()), value()) is version and sqldiff._version(west(ref=1, column=column, op=op, values=()), value()) is False


# ---- joins ---------------------------------------------------------------------------------------------------------------------------
def joined(*edges, table=CUSTOMERS, r=None, **more):
    """The certified statement joined to one table on these columns, as (ours, its)."""
    return parts(value(refs={1: ORDERS, 2: table}, edges=[((1, a, True), (2, b, True)) for a, b in edges], **more), r=r).get("join")


def test_a_join_on_the_key_of_the_lookup_and_on_nothing_else():
    bare = route(joins=[{"table": CUSTOMERS, "keys": ["customer_id"], "optional": True}])
    on = route(joins=[{"table": CUSTOMERS, "keys": ["customer_id"], "on": ["buyer_id"], "optional": True}])
    assert joined(("customer_id", "customer_id"), r=bare) is None and joined(("buyer_id", "customer_id"), r=on) is None and joined(("seller_id", "customer_id"), r=on) == OPEN("other_join_key", "extra") == joined(("parent_customer_id", "customer_id"), r=bare)
    assert joined(("customer_id", "customer_id"), ("region", "region"), r=bare) == OPEN("other_join_key", "extra") and joined(("customer_id", "name"), r=bare)[0][2] in ("key_not_known", "other_join_key")


def test_a_calendar_is_joined_on_the_day_the_period_is_on():
    days = "main.ref.calendar"
    cal = lambda on=None, keys=("calendar_date",): route(joins=[{"table": days, "keys": list(keys), "optional": True, **({"on": [on]} if on else {})}])  # noqa: E731
    assert joined(("order_date", "calendar_date"), table=days, r=cal()) is None and joined(("ship_date", "calendar_date"), table=days, r=cal()) == OPEN("other_join_key", "extra") and joined(("ship_date", "calendar_date"), table=days, r=cal("ship_date")) is None
    assert joined(("order_date", "calendar_date"), table=days, r=cal(), dated_on=None, period=()) == OPEN("other_join_key", "extra") and joined(("order_date", "calendar_date"), ("region", "region"), table=days, r=cal(keys=("calendar_date", "region"))) == OPEN("other_join_key", "extra")
    half = value(refs={1: ORDERS, 2: days}, edges=[((1, "order_date", False), (2, "calendar_date", True))])
    assert parts(half, r=cal()).get("join") == OPEN("other_join_key", "extra")


def test_a_chain_of_joins_is_followed_from_the_figure_s_own_table():
    stores = "main.ref.stores"
    r = route(joins=[{"table": CUSTOMERS, "keys": ["customer_id"], "optional": True}, {"table": stores, "keys": ["store_id"], "optional": True}], unique_keys={ORDERS: ["order_id"]})
    chain = [((3, "store_id", True), (2, "store_id", True)), ((2, "customer_id", True), (1, "customer_id", True))]
    for refs in ({1: ORDERS, 2: CUSTOMERS, 3: stores}, {3: stores, 2: CUSTOMERS, 1: ORDERS}):
        for edges in (chain, chain[::-1]):
            assert parts(value(refs=refs, edges=edges), r=r) == {}, "whatever the order they are written in"
    loose = parts(value(refs={1: ORDERS, 2: CUSTOMERS, 3: stores}, edges=chain[1:]), r=r)["join"]
    assert loose == OPEN("key_not_known", "fan_out_possible")
    assert parts(value(refs={1: ORDERS, 3: OTHER, 2: CUSTOMERS}, edges=[*chain[1:], ((3, "x", True), (2, "x", True))]), r=r, repeats={(OTHER, ("x",)): 2})["join"] == [("different", "fan_out", None)]


def test_how_many_rows_a_key_has():
    rows = lambda keys, unique=None, repeats=None: sqldiff._rows_per_key(LINES, set(keys), unique or {}, repeats or {})  # noqa: E731
    both = {LINES: ["order_id", "line_no"]}
    assert rows(["order_id", "line_no"], both) == 1 == rows(["order_id", "line_no", "x"], both) and rows(["order_id"], both) is True and rows(["x"], both) is None is rows(["order_id", "x"], both) and rows(["order_id"], {ORDERS: ["order_id"]}) is None
    two = {LINES: [["order_id", "line_no"], ["line_id"]]}
    assert rows(["line_id"], two) == 1 == rows(["Line_ID".lower()], two) and rows(["order_id"], two) is None and rows([], {LINES: [["a"], ["b"]]}) is True and rows(["a"], {LINES: []}) is None
    seen = lambda n, keys=("order_id",): rows(["order_id"], None, {(LINES, keys): n})  # noqa: E731
    assert seen(1) == 1 and seen(2) is True and seen(0) is None is seen(None) and seen(2, ("order_id", "x")) is None and seen(1, ("order_id", "x")) is None and rows(["order_id", "x"], None, {(LINES, ("order_id",)): 1}) == 1 and rows(["order_id", "x"], None, {(LINES, ("order_id",)): 3}) is None


def test_the_current_row_of_a_lookup_is_one_row():
    r = route(joins=[], unique_keys={})
    join = lambda *f, **more: parts(value(refs={1: ORDERS, 2: OTHER}, edges=[((1, "k", True), (2, "k", True))], filters=[west(), *f], **more), r=r, repeats={(OTHER, ("k",)): 3}).get("join")  # noqa: E731
    assert join() == [("different", "fan_out", None)] and join(west(ref=2, column="is_current", values=(True,))) is None and join(west(ref=1, column="is_current", values=(True,))) == [("different", "fan_out", None)] == join(west(ref=2, column="name", values=("x",)))


def test_a_view_that_joins_what_nobody_read():
    under = lambda **k: route(base=ORDERS, source="main.gold.revenue", on_base=route(unknown=["joins"], joins=[]), **k)  # noqa: E731
    assert parts(value(), r=under()) == {"join": OPEN("not_known")} and parts(value(refs={1: ORDERS, 2: OTHER}), r=under())["join"] == OPEN("not_known", "fan_out_possible") and "join" not in parts(value(), r=route(unknown=["joins"], joins=[]))


# ---- groups, rows and several figures ---------------------------------------------------------------------------------------------------
def test_a_group_may_be_held_to_one_value_by_what_was_not_read():
    split = {"keys": [("col", "region", "region")]}
    assert parts(value(**split))["grain"] == [("different", "extra", None)] and parts(value(**split, unknown={"filter": "odd"}))["grain"] == OPEN("condition_not_read") == parts(value(**split, unknown={"window": "odd"}))["grain"] and parts(value(**split, unknown={"rows": "odd"}))["grain"][0][0] == "different"
    assert parts(value(**split), r=route(unknown=["grain"]))["grain"] == OPEN("not_known") == parts(value(), r=route(unknown=["grain"]))["grain"]


@pytest.mark.parametrize("rows, said", [({}, None), ({"repeated": True}, [("different", "fan_out", None)]), ({"sample": True}, [("different", "narrower", None)]), ({"limit": 1}, [("different", "narrower", None)]), ({"limit": 1000}, [("different", "narrower", None)]), ({"limit": 1001}, OPEN("limit")), ({"limit": 0}, OPEN("limit")), ({"having": True}, OPEN("having"))])
def test_rows_that_were_left_out_before_adding_up(rows, said):
    assert parts(value(rows=rows)).get("rows") == said
    assert parts(value(rows={"limit": 5}, aggregate=None))["rows"] == OPEN("limit") and parts(value(rows=rows, unknown={"rows": "odd"}))["rows"] == (said if "repeated" in rows else OPEN("odd"))


def test_two_figures_agree_part_by_part():
    got = parts(value(), more=[[value(measure=("col", "tax"))]])
    assert got == {"measure": OPEN("several_figures")} and parts(value(measure=("col", "tax")), more=[[value(measure=("col", "tax"))]]) == {"measure": [("different", "other", None)]} == parts(value(measure=("col", "tax")))
    assert parts(value(measure=("col", "tax")), more=[[value(measure=("col", "fee"))]]) == {"measure": OPEN("several_figures")}, "both are wrong and not in the same way"


@pytest.mark.parametrize("kinds, head", [([], "unclear"), (["same"], "none"), (["same", "not_stated"], "none"), (["not_stated"], "unclear"), (["same", "not_read"], "unclear"), (["same", "window"], "window"), (["window", "source"], "source"), (["grain", "join"], "fan_out"), (["rows"], "partial_rows"), (["rows", "agent"], "agent")])
def test_the_leading_difference(kinds, head):
    P = sqldiff.Part
    made = {"same": P("source", "same"), "not_stated": P("agent", why="not_stated"), "not_read": P("window", why="not_read")}
    assert sqldiff.headline([made.get(k) or P(k, "different", "other") for k in kinds]) == head


@pytest.mark.parametrize("part, relation, why, kind", [("filter", "extra", None, "extra_filter"), ("filter", "missing", None, "missing_filter"), ("filter", "missing", "segment", "segment"), ("filter", "wider", None, "segment"), ("join", "extra", None, "fan_out"), ("rows", "narrower", None, "partial_rows"), ("rows", "fan_out", None, "fan_out"), ("source", "other", None, "source")])
def test_what_a_difference_is_called(part, relation, why, kind):
    assert sqldiff.kind(sqldiff.Part(part, "different", relation, why=why)) == kind


# ---- a period by its name -------------------------------------------------------------------------------------------------------------------
def test_a_period_asked_for_by_name():
    def asked(name, *labels, source=ORDERS, quality="partial", reasons=("unknown_period",), owner=1):
        alts = [value(tables=[source], refs={1: source}, period=(), label=(r, n) if n else None, unknown={"window": "unknown_period"}, owner=owner) for r, n in labels]
        shape = QueryShape(quality, list(reasons), values=[alts], today=TODAY)
        ps = sqldiff.compare(shape, route())
        q = sqldiff.by_name(shape, ps, name)
        w = next(p for p in ps if p.part == "window")
        return q, w.outcome, w.why, w.found_window == w.expected_window
    assert asked("last_month", (1, "Last Month")) == ("exact", "same", None, True) and asked("last_month", (1, "last_month"), reasons=("unknown_period", "x")) == ("partial", "same", None, True) == asked("last_month", (1, "last_month"), quality="partial", reasons=())
    for args in ((None, (1, "last_month")), ("last_month", (1, "last_quarter")), ("last_month", (1, None)), ("my_own_period", (1, "my_own_period")), ("last_month", (1, "last_month"), (1, "last_quarter"))):
        assert asked(*args)[:3] == ("partial", "cannot_tell", "unknown_period") or len(args) > 2 and asked(*args)[1] == "cannot_tell", args
    assert asked("last_month", (2, "last_month"))[1] == "cannot_tell" and asked("last_month", (1, "last_month"), (2, "last_month"))[1] == "same"
    assert asked("last_month", (1, "last_month"), source=OTHER) == ("partial", "cannot_tell", "label_of_another_table", False) and asked("last_month", (1, "last_quarter"), source=OTHER)[2] == "unknown_period"
    assert not sqldiff.names_period(QueryShape("exact", values=[]), "last_month")


def test_the_written_statement_gives_the_same_story():
    """What is made by hand above is what the reader gives for a written statement."""
    assert told(statement(where="region = 'west' AND plan = 'ppo'")) == {"filter": ("different", "extra", None)} and told(f"SELECT SUM(amount) FROM {ORDERS} WHERE {IN_NOV}") == {"filter": ("different", "missing", None)}
    assert sqlshape.read(statement(), AT).values[0][0].measure == AMOUNT and TODAY == date(2026, 12, 15)
