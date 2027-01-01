"""What one figure was made of and what it would have been otherwise, with a platform that adds up a few rows written here."""
import types
from datetime import date

import pytest

from agents.repairer import figures
from agents.repairer.figures import FIRST, LAST, Bench, Reading, Share
from core import periods, sqldiff
from core.config import Config
from core.platform import Asked, CertifiedRoute, Interval, QuestionContext, Variant, Verified
from tests.behaviour.desk import BASE

T = "main.s.orders"
SEP, OCT = Interval(date(2026, 9, 1), date(2026, 10, 1)), Interval(date(2026, 10, 1), date(2026, 11, 1))
IN_OCT = "sold >= DATE '2026-10-01' AND sold < DATE '2026-11-01'"
ROWS = [{"id": n, "sold": date(2026, 9 + n % 2, 1 + n % 28), "region": ("west", "east", "north")[n % 3], "state": "paid" if n % 4 else "open", "net": 10.0 + n * n % 97, "gross": 20.0 + n * 7 % 31, "buyer": n % 5} for n in range(1, 61)]


def figure(spec):
    hit = [r for r in ROWS if (not spec.window or spec.window.start <= r["sold"] < spec.window.end) and all(r[c] in (v if isinstance(v, list) else [v]) for c, v in spec.filters.items())]
    vs = hit if spec.measure == "*" else [r[spec.measure] for r in hit]
    if spec.aggregate in ("count", "count_distinct"):
        return float(len(vs) if spec.aggregate == "count" else len(set(vs)))
    return {"sum": sum, "avg": lambda v: sum(v) / len(v), "min": min, "max": max}[spec.aggregate](vs) if vs else None


def certified(**kw):
    return CertifiedRoute(**{"source": T, "measure": "net", "aggregate": "sum", "window": OCT, "filters": {"state": "paid"}, "unique_keys": {T: ["id"]}, "time_column": "sold", **kw})


class Platform:
    def __init__(self, route, **kw):
        self.route, self.asked, self.cost, self.reason, self.near, self.named, self.rows, self.left = route, [], 0.02, None, {}, [], None, []
        self.__dict__.update(kw)

    def certified_route(self, question, at=None):
        return self.near.get(question, self.route)

    def describe(self, question):
        return QuestionContext(metric="net", source=T, measure="net", window="last_month", segment="west")

    def definitions(self, question):
        return self.named

    def join_max_rows(self, table, keys):
        self.asked.append((table, tuple(keys)))
        return self.rows

    def recompute(self, spec, at=None):
        self.asked.append(spec)
        v = None if self.reason else figure(spec)
        return Verified(v, "metric_view", None if v is not None else self.reason or "no_number", self.cost)

    def value_as_of(self, spec, at):
        v = self.recompute(spec)
        return Verified(None if v.value is None else v.value + 1, v.route, v.reason, v.cost)

    def gaps(self):
        out, self.left = self.left, []
        return out


def case(sql, route="given", cfg=None, context=None, cited=(), gaps=None, **kw):
    p = Platform(certified() if route == "given" else route, **kw)
    context = context or QuestionContext(metric="net")
    return types.SimpleNamespace(platform=p, cfg=cfg or BASE, turn={"sql": sql, "time": "2026-11-02T09:00:00+00:00", "agent": None, "cited_assets": list(cited)}, context=lambda: context, asked=lambda: Asked("What was net?", "net"), gaps=gaps or [])


def statement(select="SUM(net)", where=f"state = 'paid' AND {IN_OCT}", table=T, more=""):
    return f"SELECT {select} FROM {table} WHERE {where} {more}"


def reading(*a, **kw):
    return figures.read(case(statement(*a, **{k: kw.pop(k) for k in ("more", "table", "where", "select") if k in kw}), **kw))


# ---- clause by clause -------------------------------------------------------------------------------------------------------------
def test_the_certified_statement_differs_in_nothing():
    r = reading()
    assert r.quality == "exact" and r.differ() == r.changed() == r.open() == [] and not r.elsewhere() and not r.counted() and r.tables == [T] and r.used == {**r.certified, "filter": {"state": "paid"}} and r.certified == {"source": T, "measure": "net", "aggregate": "sum", "window": OCT, "filter": {"state": "paid"}, "join": {}}


@pytest.mark.parametrize("kw, part, as_used", [({"select": "SUM(gross)"}, "measure", "gross"), ({"select": "AVG(net)"}, "aggregate", "avg"), ({"where": "state = 'paid' AND sold >= DATE '2026-09-01' AND sold < DATE '2026-10-01'"}, "window", SEP), ({"where": IN_OCT}, "filter", {}), ({"where": f"state = 'open' AND {IN_OCT}"}, "filter", {"state": "open"}), ({"where": f"state IN ('paid', 'open') AND {IN_OCT}"}, "filter", {"state": ["open", "paid"]}), ({"where": f"state = 'paid' AND region = 'west' AND {IN_OCT}"}, "filter", {"state": "paid", "region": "west"}), ({"where": "state = 'paid'"}, "window", None)])
def test_one_clause_otherwise(kw, part, as_used):
    r = reading(**kw)
    assert r.differ() == [part]
    if as_used is not None:
        assert r.changed() == [part] and r.used[part] == as_used and all(r.used[c] == r.certified[c] for c in figures.CLAUSES if c != part)


def test_another_table():
    r = reading(table="main.s.copy")
    assert r.elsewhere() and r.differ()[0] == "source" and "source" not in r.changed() and r.used["source"] == "main.s.copy"
    assert Reading().elsewhere() and Reading(certified={"source": T}, used={"source": None}).elsewhere() and not Reading(certified={"source": T}, used={"source": T.upper()}).elsewhere() and Reading().tables == [] and not Reading().counted()


def test_a_statement_that_counts_rows():
    r = reading("COUNT(*)", route=certified(measure="id", aggregate="count"))
    assert r.counted() and r.used["measure"] == "id" and r.changed() == []
    r = reading("COUNT(*)")
    assert r.used["measure"] == "id" and r.used["aggregate"] == "count", "the key names a row"
    assert reading("COUNT(*)", route=certified(unique_keys={T: ["id", "line"]})).used["measure"] == "*" and reading("COUNT(*)", route=certified(unique_keys={})).used["measure"] == "*" and not reading("COUNT(id)").counted()


def test_what_has_no_closed_form():
    sampled = figures.read(c := case(f"SELECT SUM(net) FROM {T} TABLESAMPLE (10 PERCENT) WHERE state = 'paid' AND {IN_OCT}"))
    assert reading("SUM(net + gross)").used["measure"] is None and sampled.used["rows"] is None and "rows" not in reading().used and Bench(c, sampled, 1.0).spec(Bench(c, sampled, 1.0).mix(["rows"])) is None
    assert reading(where=f"net > 5 AND {IN_OCT}").used["filter"] is None and reading(where=f"(state = 'paid' OR region = 'west') AND {IN_OCT}").used["filter"] is None
    r = reading(where=f"state = 'paid' AND sold >= TIMESTAMP '2026-10-01 05:00:00' AND sold < DATE '2026-11-01'")
    assert r.used["window"] is None
    assert figures.read(case("SELECT SUM(net), SUM(gross) FROM main.s.orders")).value is None and figures.read(case("not sql (")).used == {} and figures.read(case(None)).quality == "unreadable"


def test_the_reader_may_be_switched_off():
    r = reading(cfg=Config({**BASE.data, "features": {**BASE.data["features"], "sql_parser": False}}))
    assert r.route and (r.quality, r.shape, r.value, r.certified, r.used) == ("unreadable", None, None, {}, {})


def test_without_a_certified_route():
    r = reading(route=None, context=QuestionContext())
    assert r.route is None and r.certified == {} and r.parts == [] and r.used["source"] == T and r.used["measure"] == "net" and r.used["window"] == OCT and r.used["filter"] == {"state": "paid"}
    c = case(statement(), route=None, context=QuestionContext(source=T, measure="net", window="last_month", segment="west", agent="a"))
    got = figures.route(c)
    assert (got.source, got.measure, got.aggregate, got.window, got.segment, got.agent, got.provenance, got.unknown) == (T, "net", None, OCT, "west", "a", "ontology", ["aggregate", "filters"]) and figures.route(c, "another").window == OCT and figures.route(case("x", route=None, context=QuestionContext(measure="net"))).measure == "net" and figures.route(case("x", route=None, context=QuestionContext(segment="west"))) is None


@pytest.mark.parametrize("kw, field, want", [({"unknown": ["source"]}, "source", None), ({"unknown": ["measure"]}, "measure", None), ({"unknown": ["aggregate"]}, "aggregate", None), ({"unknown": ["window"]}, "window", None), ({"unknown": ["filters"]}, "filter", None), ({"unknown": ["segment"]}, "filter", None), ({"segment": "west", "filters": {}}, "filter", None), ({"segment": "west"}, "filter", {"state": "paid"}), ({"filters": None}, "filter", {}), ({"joins": ["main.s.x"]}, "join", None), ({"joins": [{"table": "x", "optional": True}, {"table": "x", "kind": "left"}, {"table": "x", "kind": "many_to_one"}]}, "join", {}), ({"joins": [{"table": "x", "kind": "inner"}]}, "join", None)])
def test_what_the_route_does_not_say(kw, field, want):
    out = figures._certified(certified(**kw))
    assert out[field] == want and {k: v for k, v in out.items() if k != field} == {k: v for k, v in figures._certified(certified()).items() if k != field}


def test_a_join_that_repeats_rows():
    sql = f"SELECT SUM(o.net) FROM {T} o JOIN main.s.lines l ON o.id = l.order_id WHERE o.state = 'paid' AND o.sold >= DATE '2026-10-01' AND o.sold < DATE '2026-11-01'"
    c = case(sql, rows=3)
    r = figures.read(c)
    assert c.platform.asked == [("main.s.lines", ("order_id",))] and r.used["join"] == {"table": "main.s.lines", "on": {"id": "order_id"}, "kind": "inner"} and r.differ() == ["join"]
    assert figures.read(case(sql.replace(" JOIN", " LEFT JOIN"), rows=3)).used["join"]["kind"] == "left" and figures.read(case(sql, rows=1)).differ() == []
    c = case(sql, rows=3, route=certified(unique_keys={T: ["id"], "main.s.lines": ["order_id"]}))
    assert figures.read(c).used["join"] is not None and c.platform.asked == [], "the route says how often the key occurs"
    two = sql.replace(" WHERE", " JOIN main.s.more m ON o.id = m.order_id WHERE")
    assert figures.read(case(two, rows=3)).used["join"] is None
    short = case(sql.replace("main.s.lines", "lines"), rows=3, cited=["main.s.lines", T])
    assert figures.read(short).used["join"]["table"] == "main.s.lines" and figures.full_name(short, "other") == "other" and figures.full_name(short, "main.s.lines") == "main.s.lines"


# ---- periods with more than one meaning ------------------------------------------------------------------------------------------------
def test_the_periods_dates_may_stand_for():
    D = periods.DAY
    assert figures.windows(None) == []
    v = figures.read(case(statement())).value
    one = v.period[0][0]
    base = dict(vars(v))
    def held(*period, **kw):
        return figures.windows(types.SimpleNamespace(**{**base, "period": tuple(period), **kw}))
    assert held((one,)) == [OCT] and held((one,), mixed=True) == [] and held((one,), unknown={"window": "x"}) == [] and held((one, one)) == [] and held((one,), (one,)) == [OCT]
    lo, hi = one
    assert held(((lo, hi + 1),)) == [OCT] and held(((lo, hi + 2),)) == [] and held(((lo + 1, hi),)) == [] and held(((periods.LO, hi),)) == [Interval(FIRST, OCT.end)] and held(((lo, periods.HI),)) == [Interval(OCT.start, LAST)]
    assert held((one,), ((lo, hi - D),)) == [OCT, Interval(OCT.start, date(2026, 10, 31))]


def doubtful(c, r, *held):
    """The same reading with its period in doubt between `held`."""
    r.value.period = tuple((periods_of(w),) for w in held)
    r.used["window"] = None
    r.parts = [p for p in r.parts if p.part != "window"] + [sqldiff.Part("window", "cannot_tell", why="boundary")]
    return Bench(c, r, 1.0)


def periods_of(w):
    lo, hi = figures.read(case(statement())).value.period[0][0]
    days = lambda d: (d - OCT.start).days * periods.DAY  # noqa: E731
    return lo + days(w.start), hi + days(w.end) - days(OCT.end)


NEARLY = Interval(OCT.start, date(2026, 10, 31))


def test_dates_in_doubt_are_settled_by_the_answer():
    c = case(statement())
    full, short = figure(figures.RecomputeSpec(T, "net", "sum", OCT, {"state": "paid"})), figure(figures.RecomputeSpec(T, "net", "sum", Interval(OCT.start, date(2026, 10, 20)), {"state": "paid"}))
    W = Interval(OCT.start, date(2026, 10, 20))
    assert full != short
    b = doubtful(c, figures.read(c), W, OCT)
    assert figures.settle(b, short, 0.001) and b.r.used["window"] == W
    part = next(p for p in b.r.parts if p.part == "window")
    assert (part.outcome, part.why, part.relation, part.found_window) == ("different", "recomputed", "off_by_one_day", W)
    b = doubtful(c, figures.read(c), W, OCT)
    assert figures.settle(b, full, 0.001) and next(p for p in b.r.parts if p.part == "window").outcome == "same" and b.r.used["window"] == OCT
    for said in (1.0, None):
        b = doubtful(c, figures.read(c), W, OCT)
        assert not figures.settle(b, said, 0.001) and b.r.used["window"] is None
    b = doubtful(c, figures.read(c), NEARLY, OCT)
    assert not [r for r in ROWS if r["sold"] == date(2026, 10, 31)] and figures.settle(b, 1.0, 0.001) and b.r.used["window"] == OCT, "the day in doubt holds nothing"
    b = doubtful(c, figures.read(c), OCT)
    assert not figures.settle(b, full, 0.001)
    b = Bench(c, figures.read(c), 1.0)
    assert not figures.settle(b, full, 0.001), "nothing is in doubt"


# ---- asking for figures ---------------------------------------------------------------------------------------------------------------------
def test_a_mix_of_the_two():
    c = case(statement("AVG(gross)", where=f"state = 'open' AND {IN_OCT}"))
    b = Bench(c, figures.read(c), 1.0)
    want = lambda **kw: figure(figures.RecomputeSpec(**{"source": T, "measure": "net", "aggregate": "sum", "window": OCT, "filters": {"state": "paid"}, **kw}))  # noqa: E731
    assert b.value(b.mix()) == want() and b.value(b.mix(["measure"])) == want(measure="gross") and b.value(b.mix(["measure", "aggregate", "filter"])) == want(measure="gross", aggregate="avg", filters={"state": "open"}) and b.value(b.mix(window=SEP)) == want(window=SEP)
    assert b.asked == 4 and b.cost == 0.08 and b.value(b.mix()) and b.asked == 4, "asked for once"
    assert b.value(b.mix(), "2026-10-20") == want() + 1 and b.asked == 5
    again = Bench(c, b.r, 1.0)
    assert again.value(again.mix()) == want() and again.cost == 0


@pytest.mark.parametrize("change", [{"measure": None}, {"window": None}, {"filter": None}, {"join": None}, {"rows": None}, {"source": "main.s.copy"}, {"source": None}])
def test_what_is_not_in_the_closed_form_is_not_asked(change):
    c = case(statement())
    b = Bench(c, figures.read(c), 1.0)
    assert b.value({**b.mix(), **change}) is None and b.why == "malformed" and c.platform.asked == []


def test_a_budget():
    c = case(statement())
    b = Bench(c, figures.read(c), 0.06)
    assert [b.value(b.mix(window=Interval(date(2026, 10, k), OCT.end))) is not None for k in (1, 2, 3, 4)] == [True, True, True, False] and b.cost == 0.06 and b.why is None
    c = case(statement(), cost=0.05)
    b = Bench(c, figures.read(c), 0.09)
    assert [b.value(b.mix(window=Interval(date(2026, 10, k), OCT.end))) is not None for k in (1, 2)] == [True, False], "the next one is taken to cost what one cost"


@pytest.mark.parametrize("reason, why", [("no_route", "not_configured"), ("not_cleared", "no_access"), ("no_number", "malformed"), ("route_failed", "malformed")])
def test_why_there_is_no_figure(reason, why):
    c = case(statement(), reason=reason)
    b = Bench(c, figures.read(c), 1.0)
    assert b.value(b.mix()) is None and b.why == why


def test_a_rate_is_two_counts():
    c = case(statement())
    b = Bench(c, figures.read(c), 1.0)
    share = b.mix(measure=Share("region", ("west",), 100.0), aggregate="rate")
    hit = [r for r in ROWS if r["state"] == "paid" and r["sold"].month == 10]
    want = lambda *v: round(100 * sum(r["region"] in v for r in hit) / len(hit), 6)  # noqa: E731
    assert b.value(share) == want("west") and b.value({**share, "measure": Share("region", ("west", "east"), 100.0)}) == want("west", "east") and c.platform.asked[0].measure == "id" and c.platform.asked[0].aggregate == "count"
    for bad in ({**share, "aggregate": "sum"}, {**share, "filter": None}, {**share, "measure": Share("STATE", ("paid",), 1.0)}):
        b.why = None
        assert b.value(bad) is None and b.why == "malformed"
    assert b.value({**share, "filter": {"state": "gone"}}) is None, "of no rows there is no share"


def test_whether_there_are_rows_at_all():
    c = case(statement())
    b = Bench(c, figures.read(c), 1.0)
    assert b.empty(b.mix()) is False and b.empty(b.mix(filter={"state": "gone"})) is True and b.empty(b.mix(aggregate="count", filter={"state": "gone"})) is True and b.empty(b.mix(aggregate="count")) is False and b.empty(b.mix(aggregate="rate", measure=Share("region", ("west",), 1.0))) is False and b.empty(b.mix(filter=None)) is None
    c = case(statement(), reason="not_cleared")
    b = Bench(c, figures.read(c), 1.0)
    assert b.empty(b.mix()) is None


def test_which_value_a_rate_counts():
    sql = "100.0 * SUM(CASE WHEN region = 'west' THEN 1 ELSE 0 END) / COUNT(*)"
    def one(mine, ours, aggregate="rate", measure="region", checked=None):
        c = case(statement(sql), route=certified(measure=measure, aggregate=aggregate))
        b = Bench(c, figures.read(c), 1.0)
        b.value = lambda clauses, at=None: mine if isinstance(clauses["measure"], Share) else ours
        b.r.parts = [sqldiff.Part("measure", "cannot_tell", why="x")]
        return figures.settle_share(b, checked), b.r
    told, r = one(40.0, 40.003)
    assert told is True and r.used["measure"] == "region" and (r.parts[0].outcome, r.parts[0].why) == ("same", None)
    told, r = one(40.0, 40.1)
    assert told is False and isinstance(r.used["measure"], Share) and (r.parts[0].outcome, r.parts[0].relation) == ("different", "other")
    assert one(40.0, None)[0] is None and one(None, 40.0)[0] is None and one(40.0, None, checked=40.0)[0] is True and one(40.0, None, checked=41.0)[0] is None and one(40.0, 40.0, "sum")[0] is None and one(40.0, 40.0, measure="state")[0] is None


# ---- other metrics ------------------------------------------------------------------------------------------------------------------------------
def fits(*names):
    return QuestionContext(metric="net", ambiguous=True, variants=[Variant("rewording", "r")] + [Variant("neighbor_metric", n) for n in names])


def test_a_question_that_fits_several_metrics():
    near = {"gross?": certified(measure="gross"), "average?": certified(aggregate="avg"), "gross by another": certified(measure="gross", filters={})}
    c = case(statement("SUM(gross)"), context=fits("average?", "gross by another", "gross?"), near=near)
    assert figures.meant(c).route is near["gross?"] and figures.read(c).route is near["gross?"] and figures.read(c, "net?").route is c.platform.route
    assert figures.meant(case(statement("MIN(net)"), context=fits("average?", "gross?"), near=near)) is None and figures.meant(case(statement("SUM(gross)"), context=fits("a", "b", "c", "d", "gross?"), near={**near, **{x: certified(aggregate="avg") for x in "abcd"}})) is None, "four are looked at"
    said = figure(figures.RecomputeSpec(T, "gross", "sum", OCT, {"state": "paid"}))
    b, v = figures.taken(c, said, 1.0)
    assert v == said and b.cost == 0.02 and figures.taken(c, said + 5, 1.0) is None and figures.taken(c, None, 1.0) is None
    assert figures.taken(case(statement("SUM(gross)", where=IN_OCT), context=fits("gross?"), near=near), said, 1.0) is None


def test_whether_it_matters_which_metric_was_meant():
    near = {"gross?": certified(measure="gross"), "net?": certified(), "none?": certified(measure=None)}
    def differ(*names):
        c = case(statement(), context=fits(*names), near=near)
        b = Bench(c, figures.read(c, "x"), 1.0)
        return figures.readings_differ(c, b), b.cost
    assert differ("gross?", "net?") == (True, 0.04) and differ("net?", "net?")[0] is False and differ("gross?", "none?")[0] is None and differ("gross?")[0] is None


@pytest.mark.parametrize("select, named, near, want", [("SUM(net)", [], {}, "same"), ("SUM(gross)", [], {}, None), ("AVG(net)", [], {}, None), ("SUM(gross)", [("gross", "sum", T, False)], {}, "certified"), ("SUM(gross)", [("gross", "sum", T, True)], {}, None), ("SUM(gross)", [("gross", "avg", T, False)], {}, None), ("SUM(gross)", [("GROSS", "sum", None, False)], {}, "certified"), ("SUM(gross)", [("gross", "sum", "main.s.x", False)], {}, None), ("SUM(gross)", [], {"n": certified(measure="Gross")}, "neighbour"), ("SUM(gross)", [], {"n": certified(measure="gross", aggregate="avg")}, None), ("SUM(net + gross)", [], {}, None)])
def test_what_the_statement_added_up(select, named, near, want):
    defs = [types.SimpleNamespace(measure=m, aggregate=a, source=s, is_default=d) for m, a, s, d in named]
    c = case(statement(select), named=defs, near=near, context=QuestionContext(variants=[Variant("neighbor_metric", "n")]))
    assert figures.kin(c, figures.read(c)) == want


# ---- small readings ------------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("a, b, tenfold", [(5000, 5, True), (5, 5000, True), (0.5, 50, True), (5, 5, False), (5, 5.5, False), (0, 5, False), (5, None, False), (-5, 50, False), (-5, -50, True), (50.01, 5, True), (50.1, 5, False)])
def test_a_power_of_ten_apart(a, b, tenfold):
    assert figures.scaled(a, b) is tenfold


@pytest.mark.parametrize("v, said, same", [(26.8467, 26.8, True), (26.8467, 26.9, False), (26.8467, 27, False), (1000, 1000, True), (1234567, 1230000, False), (1234567, 1234000, True), (100.1, 100, True), (100.2, 100, False), (None, 5, False), (5, None, False)])
def test_the_digits_an_answer_is_written_with(v, said, same):
    assert figures.exact(v, said) is same


@pytest.mark.parametrize("v, ok", [("main.s.orders", True), ("agent:sales", True), ("net", True), ("a b", False), ("a.b.c.d", True), ("a.b.c.d.e", False), ("", False), (5, False), ("x" * 160, True), ("x" * 161, False)])
def test_a_plain_name(v, ok):
    assert figures.is_name(v) is ok


def test_a_name_somebody_typed_stays_here():
    r = Reading(shape=types.SimpleNamespace(odd={"ann", "main.s.q"}))
    assert figures.shown(r, "net") == "net" and figures.shown(r, "Ann") is None and figures.shown(r, "main.ann.x") is None and figures.shown(r, "MAIN.s.q") is None and figures.shown(r, None) is None and figures.shown(Reading(), "ann") == "ann" and figures.shown(Reading(), "a b") is None


def test_the_columns_a_figure_uses():
    r = reading()
    assert figures.columns(r, T) == {"net", "state", "sold"} and figures.columns(r, "main.s.x") == set()
    assert figures.columns(Reading(certified(filters={"Region": 1})), T) == {"net", "sold", "region"} and figures.columns(Reading(certified(time_column=None)), T) == set() and figures.columns(Reading(certified()), "main.s.x") == set() and figures.columns(Reading(), T) == set()
    sql = f"SELECT SUM(o.net) FROM {T} o JOIN main.s.buyers b ON o.buyer = b.id WHERE b.kind = 'new' AND o.{IN_OCT.replace(' AND ', ' AND o.')}"
    j = figures.read(case(sql))
    assert figures.columns(j, T) == {"net", "buyer", "sold"} and figures.columns(j, "main.s.buyers") == {"id", "kind"}


def test_what_the_platform_could_not_read():
    c = case("x", gaps=[{"what": "history", "reason": "no_access"}], left=[{"what": "history", "reason": "no_access"}, {"what": "lineage", "reason": "malformed"}, {"what": "odd", "reason": "no_access"}, {"what": "lineage", "reason": "odd"}])
    got = figures.gaps(c)
    assert [(f.claim, f.value) for f in got] == [("could_not_check", {"what": "history", "reason": "no_access"}), ("could_not_check", {"what": "lineage", "reason": "malformed"})] and all(f.confidence == 0.9 for f in got)


def test_a_board_read_once():
    rows = [{"claim": "a", "agent": "x", "value": {"n": 1}, "confidence": 0.5}, {"claim": "a", "agent": "y", "value": {"n": 2}, "confidence": 0.6}, {"claim": "b", "agent": "x", "value": {}, "confidence": 0.7}]
    asked = []
    b = figures.Board(types.SimpleNamespace(findings=lambda: asked.append(1) or rows, turn={"q": 1}))
    assert len(b.findings()) == 3 and b.findings("a") == rows[:2] and b.findings("a", "y") == rows[1:2] and b.findings(agent="x") == [rows[0], rows[2]] and b.first("a")["n"] == 2 and b.first("z") is None and [v["n"] for v in b.all("a")] == [1, 2] and b.turn == {"q": 1} and len(asked) == 1
