"""One small invented company for the tests of the Diagnoser, Lineage, Repairer, Sceptic, Hunter and Analyst, and the tests of
the "what if" figures they share. The company is a list of rows; a statement is SQL text that is only ever read, and every
figure is worked out from the rows by `total` below, so an agent that asks the wrong thing gets the wrong number."""
from datetime import date, datetime, timedelta, timezone

import pytest

from agents.base import Ctx
from agents.repairer import figures
from core.platform import (Answer, Asked, CertifiedRoute, Health, HistoryEvent, Interval, Platform, QuestionContext, Unavailable, Variant,
                           Verified)
from core import util

T, OLD, FEED, LANDING, MEMO, LINES = ("main.sales.orders", "main.old.orders_copy", "main.land.feed", "main.land.landing", "main.sales.memo", "main.sales.order_lines")
AT = datetime(2025, 8, 14, 10, tzinfo=timezone.utc)
JUNE, JULY = Interval(date(2025, 6, 1), date(2025, 7, 1)), Interval(date(2025, 7, 1), date(2025, 8, 1))
QUESTION, OWN = "What was net sales last month for north?", "agent:sales"
WHERE = "o.sold_on >= DATE '2025-07-01' AND o.sold_on < DATE '2025-08-01' AND o.status = 'paid' AND o.region = 'north'"


def rows():
    """Every day from May on: three regions, one refunded row in five, net and gross that move apart."""
    out, n = [], 0
    for d in range(105):
        for k, region in enumerate(("north", "south", "west")):
            for j in range(3):
                n += 1
                net = 100 + 7 * ((n * 37) % 23) + 40 * k + d
                out.append({"order_id": n, "sold_on": date(2025, 5, 1) + timedelta(days=d), "region": region, "status": "refunded" if n % 5 == 0 else "paid",
                            "net": float(net), "gross": round(net * (1.2 + 0.01 * (n % 9)), 2), "buyer_id": n % 41})
    return out


def total(data, spec) -> float | None:
    """The figure of one closed query over the rows, the way a warehouse would give it."""
    hit = [r for r in data if (spec.window is None or spec.window.start <= r["sold_on"] < spec.window.end)
           and all(r.get(c) in (v if isinstance(v, list) else [v]) for c, v in spec.filters.items())]
    if spec.join:
        hit = [r for r in hit for _ in range(1 + r["order_id"] % 3)]            # one to three lines for each order
    vs = [r[spec.measure] for r in hit if spec.measure == "*" or r.get(spec.measure) is not None] if spec.measure != "*" else hit
    if spec.aggregate == "count":
        return float(len(vs))
    if spec.aggregate == "count_distinct":
        return float(len(set(vs)))
    if not vs:
        return None
    return round({"sum": sum, "avg": lambda x: sum(x) / len(x), "max": max, "min": min}[spec.aggregate](vs), 4)


class Company(Platform):
    name = "sim"

    def __init__(self, cfg, store, **change):
        super().__init__(cfg, store)
        self.route = CertifiedRoute(T, "net", "sum", JULY, {"status": "paid", "region": "north"}, "north", OWN, [], {T: ["order_id"]}, "metric_view", [], "sold_on")
        self.versions = {T: [(AT - timedelta(hours=8 + 24 * k), "data_load", rows()) for k in range(6)]}      # newest first
        self.health, self.edges = {}, []
        self.context = QuestionContext("net_sales", "sales", "sales_team", False, True, 1, [Variant("rewording", "Net sales last month, north"), Variant("time_window", "What was net sales in June for north?"),
                                                                                             Variant("neighbor_metric", "What was gross sales last month for north?")])
        self.others = {"What was gross sales last month for north?": CertifiedRoute(T, "gross", "sum", JULY, {"status": "paid", "region": "north"}, "north", OWN, time_column="sold_on")}
        self.known, self.checker, self.away, self.asked, self.gapped, self.cost = [], None, set(), [], [], 0.02
        self.genie = lambda lacks: False              # does Genie One get it right, with these taken away?
        self.follow = Asked(QUESTION)
        for k, v in change.items():
            setattr(self, k, v)

    def _call(self, name, what=None):
        self.asked.append((name, what))
        if name in self.away:
            raise Unavailable(name)

    def at(self, table, when):
        when = AT if when is None else util.parse_ts(when)
        return next((r for t, _, r in self.versions.get(table, []) if t <= when), None)

    def recompute(self, spec, at=None):
        self._call("recompute", spec)
        data = self.at(spec.source, at)
        return Verified(None, reason="not_cleared", cost=0.0) if data is None else self._told(data, spec)

    def _told(self, data, spec):
        if spec.aggregate not in figures.AGGREGATES:
            return Verified(None, reason="no_route", cost=0.0)            # core/certified.py has no such query
        v = total(data, spec)
        return Verified(v, reason="no_number" if v is None else None, cost=self.cost)

    def value_as_of(self, spec, version_at):
        self._call("value_as_of", version_at)
        data = self.at(spec.source, version_at)
        return Verified(None, reason="no_number", cost=self.cost) if data is None else self._told(data, spec)

    def certified_route(self, question, at=None):
        self._call("certified_route", question)
        return self.others[question] if question in self.others else self.route

    def definitions(self, question):
        return self.known

    def describe(self, question):
        return self.context

    def resolve(self, turns):
        return self.follow

    def verify(self, question, at=None, asked=None):
        self._call("verify", question)
        return Verified(self.checker(question) if self.checker else None, reason=None, cost=0.1)

    def asset_health(self, asset, at=None):
        self._call("asset_health", asset)
        assert util.iso(AT) <= at <= util.iso(AT + timedelta(hours=2)), "health is asked for as it was when the answer was given, and once more within two hours of it"
        return self.health.get(asset, Health(True, True, 8.0, True) if asset in (T, OLD, FEED, LANDING, MEMO, LINES) else Health())

    def history(self, asset, until=None):
        self._call("history", asset)
        end = util.parse_ts(until) if until else AT
        return [HistoryEvent(util.iso(t), op, len(r)) for t, op, r in reversed(self.versions.get(asset, [])) if t <= end] or None

    def lineage(self, asset, depth=3):
        self._call("lineage", asset)
        return self.edges

    def gaps(self):
        out, self.gapped = self.gapped, []
        return out

    def test_identities(self, assets):
        return [{"name": f"without-{n}", "lacks": [a]} for n, a in enumerate(assets)]

    def ask(self, question, identity=None, candidate_fix=None):
        self._call("ask", tuple((identity or {}).get("lacks") or ()))
        right = self.genie(tuple((identity or {}).get("lacks") or ()))
        value = 100.0 if right else 7.0
        return Answer(str(value), value, [T], OWN, cost=0.05)


def spec(**change):
    from core.platform import RecomputeSpec
    return RecomputeSpec(**{"source": T, "measure": "net", "aggregate": "sum", "window": JULY, "filters": {"status": "paid", "region": "north"}} | change)


RIGHT = total(rows(), spec())


def scene(store, cfg, sql=None, answer=None, board=(), turn=None, **change):
    """One case: the statement Genie One ran, what it answered, and what is already on the board."""
    store.insert("turns", {"turn_id": "t1", "time": util.iso(AT), "conversation_id": "c1", "person_hash": "p", "team": "x", "question": QUESTION, "answer": f"It was {answer}", "cited_assets": [T],
                           "agent": OWN, "sql": sql or f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE}", "status": "ok", "pattern_key": "k", **(turn or {})})
    case = {"case_id": "case1", "turn_id": "t1", "turn_ids": ["t1"], "pattern_key": "k", "state": "investigate", "opened_at": util.iso(AT)}
    store.insert("cases", case)
    ctx = Ctx(store, cfg, Company(cfg, store, **change), case)
    for n, (agent, claim, value, confidence) in enumerate(board):
        store.insert("findings", {"finding_id": f"f{n}", "case_id": "case1", "agent": agent, "claim": claim, "value": value, "evidence": [], "confidence": confidence, "cost": 0.0, "agent_version": "1",
                                  "created_at": util.iso(AT + timedelta(seconds=n))})
    return ctx


def wrong(answer, verified=RIGHT):
    return ("verifier", "answer_incorrect", {"answer_value": answer, "verified_value": verified}, 0.9)


def right(answer=RIGHT):
    return ("verifier", "answer_correct", {"answer_value": answer, "verified_value": answer}, 0.9)


def ran(agent, ctx):
    """What the agent posted, as (claim, value) pairs, each checked against its closed shape and the agent's charter."""
    from agents.friday.agent import charter
    found = agent.run(ctx)
    for f in found:
        f.validate()
        assert f.claim in charter(agent.name)["claims"], f"{f.claim} is not in the charter of {agent.name}"
    assert sum(f.cost for f in found) <= charter(agent.name)["max_cost"] + 1e-9
    return found


def values(found, claim):
    return [f.value for f in found if f.claim == claim]


# ---- the shared figures ------------------------------------------------------------------------------
STATEMENTS = {
    "as certified": (f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE}", {}),
    "the month before": (f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE.replace('2025-07', '2025-06').replace('2025-08', '2025-07')}", {"window": JUNE}),
    "no period": (f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE o.status = 'paid' AND o.region = 'north'", {"window": Interval(figures.FIRST, figures.LAST)}),
    "from a day on": (f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE o.sold_on >= DATE '2025-07-01' AND o.status = 'paid' AND o.region = 'north'", {"window": Interval(date(2025, 7, 1), figures.LAST)}),
    "gross": (f"SELECT SUM(o.gross) AS v FROM {T} AS o WHERE {WHERE}", {"measure": "gross"}),
    "average": (f"SELECT AVG(o.net) AS v FROM {T} AS o WHERE {WHERE}", {"aggregate": "avg"}),
    "refunds counted": (f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE.replace(chr(39) + 'paid' + chr(39), chr(39) + 'paid' + chr(39)).replace(' AND o.status = ' + chr(39) + 'paid' + chr(39), '')}", {"filters": {"region": "north"}}),
    "another region": (f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE.replace('north', 'south')}", {"filters": {"status": "paid", "region": "south"}}),
    "two regions": (f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE.replace('= ' + chr(39) + 'north' + chr(39), 'IN (' + chr(39) + 'north' + chr(39) + ', ' + chr(39) + 'south' + chr(39) + ')')}", {"filters": {"status": "paid", "region": ["north", "south"]}}),
    "lines joined": (f"SELECT SUM(o.net) AS v FROM {T} AS o JOIN {LINES} AS l ON l.order_id = o.order_id WHERE {WHERE}", {"join": {"table": LINES, "on": {"order_id": "order_id"}, "kind": "inner"}}),
    "inside a step": (f"WITH s AS (SELECT * FROM {T} WHERE sold_on >= DATE '2025-06-01' AND sold_on < DATE '2025-07-01') SELECT SUM(o.net) AS v FROM s AS o WHERE o.status = 'paid' AND o.region = 'north'", {"window": JUNE}),
}


@pytest.mark.parametrize("name", STATEMENTS)
def test_a_statement_can_be_rebuilt_as_a_closed_query_that_gives_its_own_figure(store, cfg, name):
    sql, change = STATEMENTS[name]
    told = total(rows(), spec(**change))
    ctx = scene(store, cfg, sql, told)
    r = figures.read(ctx)
    bench = figures.Bench(ctx, r, 1.0)
    assert r.quality == "exact" and bench.value({**r.used}) == told
    assert r.changed() == [{"filters": "filter"}.get(k, k) for k in change]
    assert bench.value(bench.mix()) == RIGHT and bench.value(bench.mix(r.changed())) == told


TURNED = WHERE.replace("o.region = 'north'", "NOT (o.region = 'north')")


@pytest.mark.parametrize("how", ["SUM(o.net)", "COUNT(*)", "AVG(o.net)", "COUNT(DISTINCT o.buyer_id)"])
def test_a_condition_turned_round_is_all_rows_less_those_it_leaves_out(store, cfg, how):
    """Two closed queries make it, for what can be taken away. Accounts counted once each cannot."""
    col, agg = {"SUM(o.net)": ("net", "sum"), "COUNT(*)": ("*", "count"), "AVG(o.net)": ("net", "avg")}.get(how, ("buyer_id", "count_distinct"))
    told = total([r for r in rows() if r["region"] != "north"], spec(measure=col, aggregate=agg, filters={"status": "paid"}))
    ctx = scene(store, cfg, f"SELECT {how} AS v FROM {T} AS o WHERE {TURNED}", told)
    r = figures.read(ctx)
    got = figures.Bench(ctx, r, 1.0).value(r.used)
    assert "filter" in r.changed() and (got is None if agg == "count_distinct" else got == pytest.approx(told, abs=1e-3))


def test_rows_with_nothing_in_the_column_are_never_taken_for_rows_the_statement_kept(store, cfg):
    """NOT (region = 'north') drops a row with no region, and all rows less the northern ones does not. The figure is then not the answer, and proves nothing."""
    data = [{**r, "region": None} if r["order_id"] % 10 == 1 else r for r in rows()]
    told = total([r for r in data if r["region"] not in ("north", None)], spec(filters={"status": "paid"}))
    ctx = scene(store, cfg, f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {TURNED}", told, versions={T: [(AT, "data_load", data)]})
    r = figures.read(ctx)
    assert not figures.same(figures.Bench(ctx, r, 1.0).value(r.used), told, 0.02)


PAID = CertifiedRoute(T, "status", "rate", JULY, {"region": "north"}, "north", OWN, [], {T: ["order_id"]}, "metric_view", [], "sold_on")
SHARE = f"SELECT 100.0 * SUM(CASE WHEN o.status = '{{}}' THEN 1 ELSE 0 END) / COUNT(*) AS v FROM {T} AS o WHERE {WHERE.replace(" AND o.status = 'paid'", '')}"


def share(value, window=JULY):
    """The share of rows with this status, in percent, straight from the rows."""
    held = [r for r in rows() if window.start <= r["sold_on"] < window.end and r["region"] == "north"]
    return 100.0 * sum(r["status"] == value for r in held) / len(held)



@pytest.mark.parametrize("known", (True, False))
def test_which_value_a_rate_counts_is_found_out_by_its_figure(store, cfg, known, monkeypatch):
    """Two counts of the closed form make a rate. The same figure as the certified rate: the same value. A platform that cannot give
    the certified rate leaves it open, and nothing is called different on the checker's word."""
    told = Company._told
    monkeypatch.setattr(Company, "_told", lambda self, data, spec: Verified(share("paid", spec.window), cost=0.02) if known and spec.aggregate == "rate" else told(self, data, spec))
    for value, same in (("paid", True), ("refunded", False)):
        ctx = scene(_new(store), cfg, SHARE.format(value), share(value), route=PAID)
        r = figures.read(ctx)
        bench = figures.Bench(ctx, r, 1.0)
        assert r.changed() == [] and bench.value(r.used) == pytest.approx(share(value), abs=1e-4)
        assert figures.settle_share(bench) is (same if known else None)
        assert r.changed() == (["measure"] if known and not same else []) and [p.outcome for p in r.parts if p.part == "measure"] == [{True: "same", False: "different"}[same] if known else "cannot_tell"]


@pytest.mark.parametrize("off,same", [(1.0, True), (1.0003, True), (1.002, None), (1.05, None), (0.9, None), (None, None)])
def test_a_checked_rate_settles_the_value_only_when_it_is_the_same_figure(store, cfg, off, same):
    """The platform cannot give the certified rate. A check a little off may be a rate of another value, and proves nothing either way."""
    ctx = scene(store, cfg, SHARE.format("paid"), share("paid"), route=PAID)
    bench = figures.Bench(ctx, figures.read(ctx), 1.0)
    assert figures.settle_share(bench, None if off is None else off * share("paid")) is same and bench.r.changed() == []


def test_a_rate_over_a_condition_turned_round_is_made_of_counts(store, cfg, monkeypatch):
    told = Company._told
    monkeypatch.setattr(Company, "_told", lambda self, data, spec: Verified(share("paid", spec.window), cost=0.02) if spec.aggregate == "rate" else told(self, data, spec))
    held = [r for r in rows() if JULY.start <= r["sold_on"] < JULY.end and r["region"] != "north"]
    want = 100.0 * sum(r["status"] == "paid" for r in held) / len(held)
    bench = figures.Bench(ctx := scene(store, cfg, SHARE.format("paid").replace("o.region = 'north'", "o.region <> 'north'"), want, route=PAID), figures.read(ctx), 1.0)
    assert figures.settle_share(bench) is True and bench.r.changed() == ["filter"]
    assert bench.value(bench.r.used) == pytest.approx(want, abs=1e-3) and bench.value(bench.mix()) == pytest.approx(share("paid"), abs=1e-3)
    assert figures.kin(ctx, bench.r) == "same"


def test_what_cannot_be_put_in_the_closed_form_is_not_known_and_nothing_is_asked(store, cfg):
    for n, sql in enumerate((f"SELECT SUM(v) FROM (SELECT o.net AS v FROM {T} AS o WHERE {WHERE} LIMIT 10) AS x", f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE} AND o.note LIKE 'n%'",
                              f"SELECT SUM(o.net * o.buyer_id) AS v FROM {T} AS o WHERE {WHERE}", "SELECT", None)):
        store.delete("turns", {"turn_id": "t1"}), store.delete("cases", {"case_id": "case1"})
        ctx = scene(store, cfg, "SELECT 1", 5.0, turn={"sql": sql})
        r = figures.read(ctx)
        bench = figures.Bench(ctx, r, 1.0)
        assert bench.value({**r.used}) is None and not [a for a in ctx.platform.asked if a[0] == "recompute"], n


def test_a_figure_is_asked_for_once_and_never_beyond_the_budget(store, cfg):
    ctx = scene(store, cfg, STATEMENTS["gross"][0], 5.0, cost=0.1)
    bench = figures.Bench(ctx, figures.read(ctx), 0.25)
    assert [bench.value(bench.mix()) for _ in range(3)] == [RIGHT] * 3 and bench.asked == 1
    assert bench.value(bench.mix(["measure"])) is not None and bench.value(bench.mix(window=JUNE)) is None      # a third would cost 0.30
    assert bench.cost == 0.2


def test_a_figure_one_agent_had_worked_out_costs_the_next_one_nothing(store, cfg):
    ctx = scene(store, cfg, STATEMENTS["gross"][0], 5.0, cost=0.1)
    for who, (paid, budget) in enumerate(((0.2, 1.0), (0.0, 0.0))):           # the second has no money at all
        bench = figures.Bench(figures.Board(ctx) if who else ctx, figures.read(ctx), budget)
        assert (bench.value(bench.mix()), bench.value(bench.mix(["measure"])), bench.cost) == (RIGHT, total(rows(), spec(measure="gross")), paid)
    assert bench.value(bench.mix(window=JUNE)) is None and len([a for a in ctx.platform.asked if a[0] == "recompute"]) == 2
    other = figures.Bench(scene(_new(store), cfg, None, 5.0), figures.read(ctx), 1.0)
    assert other.value(other.mix()) == RIGHT and other.cost == 0.02             # another case asks for itself


def _new(store):
    store.delete("turns", {"turn_id": "t1"}), store.delete("cases", {"case_id": "case1"})
    return store


def test_no_row_is_told_from_no_answer(store, cfg):
    empty = Interval(date(2024, 1, 1), date(2024, 2, 1))
    for change, clauses, said in (({}, {"window": empty}, True), ({}, {}, False), ({}, {"window": empty, "aggregate": "count", "measure": "*"}, True), ({"versions": {}}, {"window": empty}, None),
                                  ({}, {"window": empty, "aggregate": "share"}, True), ({}, {"aggregate": "share"}, False), ({}, {"source": None}, None)):
        ctx = scene(_new(store), cfg, None, 5.0, **change)
        bench = figures.Bench(ctx, figures.read(ctx), 1.0)
        assert bench.empty({**bench.mix(), **clauses}) is said, (change, clauses)


def test_a_period_without_a_figure_is_empty_and_that_takes_one_figure_to_see(store, cfg):
    ctx = scene(_new(store), cfg, None, 5.0, cost=0.1)
    bench = figures.Bench(ctx, figures.read(ctx), 0.1)
    assert bench.empty({**bench.mix(), "window": Interval(date(2024, 1, 1), date(2024, 2, 1))}) is True and bench.cost == 0.1


def test_dates_with_two_readings_are_settled_by_the_one_that_gives_the_answer(store, cfg):
    sql = STATEMENTS["as certified"][0].replace("o.sold_on >= DATE '2025-07-01' AND o.sold_on < DATE '2025-08-01'", "o.sold_on BETWEEN '2025-07-01' AND '2025-07-31'")
    short = total(rows(), spec(window=Interval(date(2025, 7, 1), date(2025, 7, 31))))
    for told, held in ((RIGHT, JULY), (short, Interval(date(2025, 7, 1), date(2025, 7, 31))), (123.0, None)):
        store.delete("turns", {"turn_id": "t1"}), store.delete("cases", {"case_id": "case1"})
        ctx = scene(store, cfg, sql, told)
        r = figures.read(ctx)
        assert len(figures.windows(r.value)) == 2 and r.used["window"] is None
        assert figures.settle(figures.Bench(ctx, r, 1.0), told, 0.0001) is (held is not None) and r.used["window"] == held


def test_another_period_with_two_readings_is_taken_by_the_one_nearest_the_answer(store, cfg):
    """Neither reading is the period asked for. Which of the two it was changes nothing about that, and the figure has to be rebuilt by one of them."""
    sql = f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE o.sold_on BETWEEN '2025-05-01' AND '2025-06-30' AND o.status = 'paid' AND o.region = 'north'"
    told = total(rows(), spec(window=Interval(date(2025, 5, 1), date(2025, 7, 1))))
    ctx = scene(store, cfg, sql, told)
    bench = figures.Bench(ctx, r := figures.read(ctx), 1.0)
    assert len(figures.windows(r.value)) == 2 and figures.settle(bench, told, 0.5) and r.used["window"] == Interval(date(2025, 5, 1), date(2025, 7, 1)) and "window" in r.changed()


def test_two_readings_that_give_the_same_figure_are_the_certified_period(store, cfg):
    data = [r for r in rows() if r["sold_on"] != date(2025, 7, 31)]
    ctx = scene(store, cfg, STATEMENTS["as certified"][0].replace("o.sold_on >= DATE '2025-07-01' AND o.sold_on < DATE '2025-08-01'", "o.sold_on BETWEEN '2025-07-01' AND '2025-07-31'"), 5.0, versions={T: [(AT.replace(month=1), "data_load", data)]})
    r = figures.read(ctx)
    assert figures.settle(figures.Bench(ctx, r, 1.0), total(data, spec()), 0.0001) is True and r.used["window"] == JULY


def test_a_day_in_doubt_that_moves_nothing_leaves_the_certified_period(store, cfg):
    """On another table neither reading can give the answer. Where both give one certified figure, the day is not what is wrong."""
    sql = STATEMENTS["as certified"][0].replace(T, OLD).replace("o.sold_on >= DATE '2025-07-01' AND o.sold_on < DATE '2025-08-01'", "o.sold_on BETWEEN '2025-07-01' AND '2025-07-31'")
    last = JULY.end - timedelta(days=1)
    for data, settled in (([r for r in rows() if r["sold_on"] != last], True), (rows(), False)):
        ctx = scene(_new(store), cfg, sql, 5.0, versions={T: [(AT.replace(month=1), "data_load", data)]})
        r = figures.read(ctx)
        assert figures.settle(figures.Bench(ctx, r, 1.0), 5.0, 0.001) is settled and r.used["window"] == (JULY if settled else None)
        assert ("window" in r.open()) is not settled


LABEL = f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE o.period = 'last_month' AND o.status = 'paid' AND o.region = 'north'"


def test_a_statement_that_names_the_period_asked_for_is_read_as_that_period(store, cfg):
    for label, window, same in (("last_month", "last_month", True), ("last_30_days", "last_month", False), ("last_30_days", "last_30_days", True)):
        ctx = scene(_new(store), cfg, LABEL.replace("last_month", label), RIGHT, context=QuestionContext("net_sales", has_definition_page=True, window=window, variants=[]))
        r = figures.read(ctx)
        assert (r.quality == "exact" and r.used.get("window") == JULY and "window" not in r.changed()) is same, (label, window)


@pytest.mark.parametrize("figure,said,same", [(26.8467, 26.8, True), (26.8467, 26.9, False), (26.84, 27.0, False), (1.0049, 1.0, False), (1234.56, 1234.6, True), (1_500_900.0, 1_500_000.0, True), (1_503_000.0, 1_500_000.0, False),
                                              (None, 5.0, False), (5.0, None, False), (-26.8467, -26.8, True), (26.8467, -26.8, False), (0.0, 0.0, True)])
def test_a_figure_agrees_to_the_digits_it_was_given_with(figure, said, same):
    assert bool(figures.exact(figure, said)) is same


OTHER = QuestionContext("net_sales", has_definition_page=False, variants=[Variant("neighbor_metric", "What was gross sales last month for north?")])
UNWRITTEN = CertifiedRoute(T, None, None, JULY, {"status": "paid", "region": "north"}, "north", OWN, [], {T: ["order_id"]}, "metric_view", ["measure"], "sold_on")


def test_an_answer_is_another_metrics_only_as_a_whole_and_to_the_digit(store, cfg):
    gross = total(rows(), spec(measure="gross"))
    for name, told, hit in (("gross", gross, True), ("gross", 1.004 * gross, False), ("gross", None, False), ("as certified", RIGHT, False),
                            ("another region", total(rows(), spec(measure="gross", filters={"status": "paid", "region": "south"})), False)):
        sql = STATEMENTS[name][0] if name != "another region" else STATEMENTS["gross"][0].replace("'north'", "'south'")
        got = figures.taken(scene(_new(store), cfg, sql, told, route=UNWRITTEN, context=OTHER), told, 1.0)
        assert (got is not None) is hit and (not hit or got[1] == gross), (name, told)
    _new(store)                 # the very figure, and a statement that cannot have given it, or that nobody can say gave it
    for sql in (STATEMENTS["gross"][0].replace("'north'", "'south'"), STATEMENTS["gross"][0] + " AND is_last_month = true"):
        ctx = scene(_new(store), cfg, sql, gross, route=UNWRITTEN, context=OTHER)
        assert figures.meant(ctx).quality == "exact" and figures.taken(ctx, gross, 1.0) is None, sql


def test_an_outage_is_not_a_figure(store, cfg):
    ctx = scene(store, cfg, None, 5.0, away={"recompute"})
    with pytest.raises(Unavailable):       # it reaches FRIDAY, who puts the case back in the queue: it is never read as "no figure"
        bench = figures.Bench(ctx, figures.read(ctx), 1.0)
        bench.value(bench.mix())


def test_no_value_written_in_a_statement_can_be_shown(store, cfg):
    ctx = scene(store, cfg, f"SELECT SUM(o.`maria okonkwo 4471`) AS v FROM {T} AS o WHERE {WHERE}", 5.0)
    r = figures.read(ctx)
    assert figures.shown(r, "maria okonkwo 4471") is None and figures.shown(r, T) == T
