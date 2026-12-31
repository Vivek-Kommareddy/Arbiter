"""The reader against statements labelled by hand (tests/reading/golden.py)."""
import collections
from datetime import date

import pytest

from core import sqldiff, sqlshape
from core.platform import CertifiedRoute, Interval
from tests.reading import golden as g

AT = "2026-12-15T10:00:00Z"
KEYS = {g.C: ["id"], g.D: ["dt"], g.L: ["order_id", "line_no"], g.R: ["id"], g.G: ["id"]}


def route(segment=None, told=True, **kw) -> CertifiedRoute:
    """The certified route. `told`: it also names the column of its period and the column of the segment."""
    r = CertifiedRoute(g.R, "net_revenue", "sum", Interval(date(2026, 11, 1), date(2026, 12, 1)), segment=segment, unique_keys=KEYS,
                       **{"joins": [{"table": g.C, "optional": True}, {"table": g.D, "optional": True}], "filters": {"plan": segment} if told and segment else {}, **kw})
    r.time_column = "order_date" if told else None
    return r


def read(sql, segment=None, r=None):
    shape = sqlshape.read(sql, AT, "UTC", 1)
    parts = sqldiff.compare(shape, r or route(segment))
    return shape, {p.part for p in parts if p.outcome == "different"}, sqldiff.headline(parts), {p.why for p in parts if p.outcome == "cannot_tell" and p.why != "not_stated"}


def test_no_labelled_statement_is_cleared_or_accused_wrongly():
    every = g.statements()
    assert len({sql for _, _, sql in every}) == len(every) >= 400, len(every)
    wrong, partial, unsettled, told = [], collections.defaultdict(list), collections.Counter(), collections.Counter()
    for truth, segment, sql in every:
        shape, different, head, why = read(sql, segment)
        assert shape.reasons != ["reader_failed"], sql
        if head == "none" and truth:
            wrong.append(("cleared", sorted(truth), sql))
        if different - truth:
            wrong.append(("accused", sorted(different - truth), sql))
        if shape.quality != "exact":
            partial[shape.reasons[0]].append(sql)
        told["same" if head == "none" else "different" if different else "unclear"] += 1
        if head == "unclear":
            unsettled.update(sorted(why) if not different else [])
    print(f"{len(every)} statements: {dict(told)}\nnot exact {sum(map(len, partial.values()))}: { {k: len(v) for k, v in partial.items()} }\nunclear because: {dict(unsettled.most_common())}")
    assert not wrong, (len(wrong), wrong[:12])
    assert sum(map(len, partial.values())) <= 0.05 * len(every), {k: v[:3] for k, v in partial.items()}
    # What is told today. Fewer is caution nobody asked for; more is progress, and moves these numbers up.
    assert told["same"] >= 170 and told["different"] >= 205 and told["unclear"] <= 0.2 * len(every), told


def test_the_same_holds_against_other_certified_figures():
    """Counts, averages, distinct counts, an expression, certified conditions and a certified join."""
    keys = {g.O: ["order_id"], g.U: ["member_id"], g.L: ["order_id", "line_no"]}
    told = collections.Counter()
    for facts, truth, sql in g.OTHER_ROUTES:
        r = CertifiedRoute(g.O, window=Interval(date(2026, 11, 1), date(2026, 12, 1)), unique_keys=keys, **facts)
        r.time_column = "order_date"
        parts = sqldiff.compare(sqlshape.read(sql, AT, "UTC", 1), r)
        different, head = {p.part for p in parts if p.outcome == "different"}, sqldiff.headline(parts)
        assert head != "none" or not truth, ("cleared", facts, sql)
        assert different <= set(truth.split()), ("accused", facts, sql, different)
        told["same" if head == "none" else "different" if different else "unclear"] += 1
    print(f"{len(g.OTHER_ROUTES)} statements: {dict(told)}")
    assert told["same"] >= 16 and told["different"] >= 14, told


def _reviewed(facts: dict, told: bool) -> CertifiedRoute:
    facts = dict(facts)
    if facts.get("window") == "ytd":
        facts["window"] = Interval(date(2026, 1, 1), date(2026, 12, 16))
    r = route(None, told)
    for k, v in facts.items():
        setattr(r, k, v)
    return r


@pytest.mark.parametrize("told", [True, False], ids=["the route names its columns", "it does not"])
def test_what_a_reviewer_broke_stays_fixed(told):
    """Labelled by what the statement gives, not by what the reader says. Ordinary ways of writing the period, keys, dates and codes."""
    every, count, wrong = g.reviewed(), collections.Counter(), []
    assert len({(repr(f), sql) for f, _, sql in every}) == len(every) >= 150
    for facts, truth, sql in every:
        shape, different, head, _ = read(sql, r=_reviewed(facts, told))
        assert shape.quality != "unreadable", (shape.reasons, sql)
        count["same" if head == "none" else "different" if different else "unclear"] += 1
        if head == "none" and truth:
            wrong.append(("cleared", sorted(truth), facts, sql))
        if different - truth:
            wrong.append(("accused", sorted(different - truth), facts, sql))
    print(f"{len(every)} statements: {dict(count)}")
    assert not wrong, (len(wrong), wrong[:12])
    assert count["different"] >= 32 and count["same"] >= (29 if told else 2), count


def test_a_route_that_names_neither_its_date_column_nor_the_segments_clears_nothing_wrongly():
    """What a platform may well leave out. The statements are the same 435; more of them stay open, none is wrong."""
    count = collections.Counter()
    for truth, segment, sql in g.statements():
        _, different, head, why = read(sql, r=route(segment, told=False))
        assert not (head == "none" and truth) and different <= truth, (head, different, truth, sql)
        count["same" if head == "none" else "different" if different else "unclear"] += 1
    print(dict(count))
    assert count["same"] >= 24 and count["different"] >= 207


def test_a_calendar_does_not_hide_the_date_column():
    """The route names the column, and the statement joins the calendar on another one."""
    sql = "SELECT SUM(r.net_revenue) FROM main.finance.revenue r JOIN main.ref.calendar d ON r.{} = d.dt WHERE d.period = 'last_month'"
    told = {c: next((p.outcome, p.why) for p in sqldiff.compare(sqlshape.read(sql.format(c), AT, "UTC", 1), route()) if p.part == "window") for c in ("order_date", "order_ts", "ship_date")}
    assert told == {"order_date": ("same", None), "order_ts": ("same", None), "ship_date": ("cannot_tell", "other_date_column")}


@pytest.mark.parametrize("total,shown,outcome", [("SUM(net_revenue) * 100", "times_100", "cannot_tell"), ("SUM(net_revenue) / 100", "per_100", "cannot_tell"), ("SUM(net_revenue) / 1000", "per_1000", "same"), ("SUM(net_revenue / 1e6)", "per_1000000", "same"), ("SUM(net_revenue)", None, "same"), ("SUM(net_revenue) / 12", None, "cannot_tell")])
def test_a_factor_is_said(total, shown, outcome):
    p = next(p for p in sqldiff.compare(sqlshape.read(f"SELECT {total} FROM {g.R} WHERE {g.NOV}", AT, "UTC", 1), route()) if p.part == "measure")
    assert (p.shown_as, p.outcome) == (shown, outcome)


def test_ordinary_statements_read_for_the_first_time():
    """79 more, labelled by whether they give the certified figure: none of the others is cleared, and none that does is accused."""
    count, wrong = collections.Counter(), []
    assert len({sql for _, _, sql in g.UNSEEN_TOO}) >= 75
    for certified, facts, sql in g.UNSEEN_TOO:
        sql = sql.replace("{NOV}", g.NOV).replace("{RN}", g.RN).format(R=g.R, C=g.C, D=g.D, L=g.L)
        _, different, head, _ = read(sql, r=_reviewed(facts, True))
        count[certified, "same" if head == "none" else "different" if different else "unclear"] += 1
        if different if certified else head == "none":
            wrong.append((certified, sorted(different), sql))
    print(dict(count))
    assert not wrong, wrong
    assert count[True, "same"] >= 17 and count[False, "different"] >= 43, count      # and most are told


@pytest.mark.parametrize("where", ["({NOV}) OR region = 'west'", "({NOV} AND region = 'west') OR (order_date = '2026-11-05' AND region = 'east')", "({NOV} AND region = region) OR order_date = '2026-11-05'"])
def test_conditions_tied_to_the_period_by_an_or_are_not_called_the_same(where):
    parts = sqldiff.compare(sqlshape.read(f"SELECT SUM(net_revenue) FROM {g.R} WHERE " + where.replace("{NOV}", g.NOV), AT, "UTC", 1), route())
    assert [(p.outcome, p.why) for p in parts if p.part == "filter"] == [("cannot_tell", "mixed_conditions")]
    assert "same" not in [p.outcome for p in parts if p.part == "window"]


@pytest.mark.parametrize("says,sql,outcome,why", [
    ({"unknown": ["filters"]}, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV}", "cannot_tell", "not_known"),
    ({"unknown": ["segment"]}, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV}", "cannot_tell", "not_known"),
    ({}, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV}", "same", None),
    ({}, "SELECT SUM(r.net_revenue) FROM {R} r JOIN {C} c ON r.customer_id = c.id WHERE {RN} AND c.valid_to IS NULL", "cannot_tell", "may_change_nothing"),
    ({}, "SELECT SUM(r.net_revenue) FROM {R} r JOIN {C} c ON r.customer_id = c.id WHERE {RN} AND c.active = true", "cannot_tell", "may_change_nothing"),
    ({}, "SELECT SUM(r.net_revenue) FROM {R} r JOIN {C} c ON r.customer_id = c.id WHERE {RN} AND c.net_revenue IS NOT NULL", "cannot_tell", "may_change_nothing"),
    ({}, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND net_revenue IS NOT NULL", "same", None),
    ({"segment": "west", "filters": {"region": "west"}}, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region IN ('west', NULL)", "cannot_tell", "null_comparison"),
    ({}, "SELECT SUM(r.net_revenue) FROM {R} r JOIN {C} c ON r.customer_id = c.id WHERE {RN} AND c.tier = 'gold'", "different", None),
])
def test_what_the_route_leaves_open_and_a_version_of_a_row(says, sql, outcome, why):
    parts = sqldiff.compare(sqlshape.read(sql.format(R=g.R, C=g.C, NOV=g.NOV, RN=g.RN), AT, "UTC", 1), route(**says))
    assert [(p.outcome, p.why) for p in parts if p.part == "filter"] == [(outcome, why)]


@pytest.mark.parametrize("a,b,same", [
    ("north", "north", True), ("north", "NORTH", None), ("Massach", "Massachusetts", None), ("US", "United States", None), ("DEU", "Germany", None), ("BCBS", "blue cross blue shield", None), ("PPO", "HMO", False), ("TX", "Canada", None),
    ("canceled", "cancelled", None), ("North America", "Americas - North", None), ("", "north", None), ("007", "7", None), ("007", "8", False), (7, 7.0, True), (7, 8, False), (1, True, None), ("1", 1, None), ("north", "south", False), ("medical", "dental", False)])
def test_two_spellings_of_one_value(a, b, same):
    assert sqldiff._same(a, b) is same and sqldiff._same(b, a) is same


@pytest.mark.parametrize("column", ["loaded_date", "etl_ts", "updated_at", "snapshot_date"])
@pytest.mark.parametrize("start,end", [("2026-11-01", "2026-12-01"), ("2026-10-01", "2026-11-01")])
def test_when_a_row_was_written_says_nothing_about_its_period(column, start, end):
    parts = sqldiff.compare(sqlshape.read(f"SELECT SUM(net_revenue) FROM {g.R} WHERE {column} >= '{start}' AND {column} < '{end}'", AT, "UTC", 1), route())
    assert [(p.outcome, p.why) for p in parts if p.part == "window"] == [("cannot_tell", "bookkeeping_date")]


@pytest.mark.parametrize("path", ["csv.`/Volumes/main/up/Dana Whitfield/claims.csv`", "csv.`/Users/dana@example.invalid/claims.csv`", "json.`dana whitfield`"])
def test_a_file_read_by_its_path_is_no_table_and_the_path_is_kept_nowhere(path):
    shape = sqlshape.read(f"SELECT SUM(net_revenue) FROM {path} WHERE {g.NOV}", AT, "UTC", 1)
    assert "dana" not in repr(shape).lower() and shape.reasons == ["file_path"] and shape.tables == []


TOLD = [      # (what the route adds, statement, the parts that differ, the headline)
    ({}, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND order_date IS NULL", {"filter"}, "extra_filter"),
    ({}, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND order_date IS NOT NULL", set(), "none"),
    ({}, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region <> 'east' AND region <> 'south'", {"filter"}, "extra_filter"),
    ({}, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region = 'east' AND region = 'south'", set(), "unclear"),
    ({"segment": "west", "filters": {"region": "west"}}, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region IN ('west', 'east') AND region <> 'east'", set(), "none"),
    ({"segment": "west", "filters": {"region": "west"}}, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region NOT IN ('west', 'east')", {"filter"}, "segment"),
    ({"measure": None, "aggregate": "count", "filters": {"region": "west"}, "segment": "west"}, "SELECT COUNT(CASE WHEN region = 'west' THEN 1 END) FROM {R} WHERE {NOV}", set(), "none"),
    ({"measure": None, "aggregate": "count"}, "SELECT COUNT(CASE WHEN region = 'west' THEN 1 END) FROM {R} WHERE {NOV}", {"filter"}, "extra_filter"),
    ({"measure": None, "aggregate": "count"}, "SELECT COUNT(CASE WHEN region = 'west' THEN 1 ELSE 0 END) FROM {R} WHERE {NOV}", set(), "unclear"),      # it counts every row; the reader leaves that open
    ({}, "SELECT SUM(net_revenue) FROM {R} WHERE period = '2026 Nov'", set(), "none"), ({}, "SELECT SUM(net_revenue) FROM {R} WHERE period = 'Oct-2026'", {"window"}, "window"),
    ({}, "SELECT SUM(v) FROM (SELECT net_revenue AS v FROM {R} WHERE {NOV} UNION ALL SELECT net_revenue FROM {R} WHERE order_date >= '2026-10-01' AND order_date < '2026-11-01')", {"window"}, "window"),
]


@pytest.mark.parametrize("says,sql,differs,kind", TOLD)
def test_what_is_told_of_a_statement(says, sql, differs, kind):
    _, different, head, _ = read(sql.format(R=g.R, NOV=g.NOV), r=_reviewed(says, True))
    assert (different, head) == (differs, kind)


def _one(sql, part, r):
    return next((p.outcome, p.relation, p.found, p.why) for p in sqldiff.compare(sqlshape.read(sql.format(R=g.R, G=g.G, NOV=g.NOV), AT, "UTC", 1), r) if p.part == part)


def test_another_table_instead_of_or_beside_the_certified_one():
    assert _one("SELECT SUM(net_revenue) FROM {G} WHERE {NOV}", "source", route()) == ("different", "other", g.G, None)
    both = "SELECT SUM(net_revenue) FROM (SELECT net_revenue FROM {R} WHERE {NOV} UNION ALL SELECT net_revenue FROM {G} WHERE order_date >= '2026-10-01' AND order_date < '2026-11-01')"
    assert _one(both, "source", route()) == ("different", "extra", g.G, None)
    assert _one(both, "window", route())[::3] == ("cannot_tell", "union_branches")      # each table has a period of its own


def test_one_other_value_where_the_segment_should_be_is_another_segment():
    """The route gives the value and not the column."""
    r = route("west", told=False)
    assert _one("SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region = 'east'", "filter", r) == ("different", "other", "region", "segment")
    assert _one("SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region = 'west'", "filter", r) == ("cannot_tell", "none", "region", "segment_column_not_stated")
    assert _one("SELECT SUM(net_revenue) FROM {R} WHERE {NOV}", "filter", r) == ("different", "missing", None, "segment")


@pytest.mark.parametrize("sql", ["SELECT SUM(net_revenue) FROM (SELECT DISTINCT ON (customer_id) customer_id, net_revenue FROM {R} WHERE {NOV})", "SELECT region FROM {R} WHERE {NOV}", "SELECT 13020000", "SELECT SUM(net_revenue) FROM {R}, {G} WHERE {NOV}"])
def test_a_statement_without_the_figure_or_with_rows_picked_from_it_is_not_cleared(sql):
    _, _, head, _ = read(sql.format(R=g.R, G=g.G, NOV=g.NOV), r=route())
    assert head != "none"
