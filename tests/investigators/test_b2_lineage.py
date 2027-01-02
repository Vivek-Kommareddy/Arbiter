"""Lineage: health as of the turn, three levels up, a reload told from a change that moved the figure. Invented data only."""
import os
import random
from datetime import timedelta

import pytest

from agents.lineage import agent as lineage
from agents.lineage.agent import Lineage
from core import util
from core.platform import CertifiedRoute, Edge, Health, Interval, QuestionContext, Unavailable, Verified
from tests.investigators.test_b2_figures import AT, Company, FEED, JULY, LANDING, MEMO, OLD, PAID, RIGHT, SHARE, T, WHERE, ran, right, rows, scene, spec, total, values

GRAPHS = 2000 if os.environ.get("ARBITER_DEEP") else 150


def loads(*events, table=T):
    """Versions, newest first: (hours before the turn, operation, rows)."""
    return {table: [(AT - timedelta(hours=h), op, r) for h, op, r in events]}


def without_last(days):
    last = AT.date() - timedelta(days=days)
    return [r for r in rows() if r["sold_on"] < last]


def doubled():
    return [{**r, "net": r["net"] * 1.4} for r in rows()]


def quarter():
    return [r for r in rows() if r["order_id"] % 4 == 0]


def flagged(hours, quality=True):
    return {T: Health(True, True, hours, quality, hours if quality else None)}


def did(s):
    """`moved`: a change moved the figure and it stayed there, which a fault does and a correction as well. The finding holds both figures and calls it unknown."""
    assert ("figure_before" in s) is ("figure_after" in s) and not ("figure_before" in s and s["material"] != "unknown")
    return "moved" if "figure_before" in s else s["material"]


SAME = [(24 * k + 27, "data_load", rows()) for k in range(4)]
CASES = {      # what happened to the certified table -> (the unhealthy source expected, material, the lead expected)
    "nothing": ({}, {}, None, None),
    "compacted": ({"health": {T: Health(True, True, 8.0, True, 3.0)}, "versions": loads((3, "metadata", rows()), *SAME)}, {}, None, "metadata"),
    "reloaded with the same rows": ({"health": {T: Health(True, True, 3.0, True, 3.0)}, "versions": loads((3, "data_load", rows()), *SAME)}, {}, None, "data_load"),
    "a column added": ({"health": {T: Health(True, True, 8.0, True, 3.0)}, "versions": loads((3, "schema_change", rows()), *SAME)}, {}, None, "schema_change"),
    "reloaded with other figures": ({"health": {T: Health(True, True, 3.0, True, 3.0)}, "versions": loads((3, "data_load", doubled()), *SAME)}, {"check": "changed_just_before", "told": "moved"}, "moved", None),
    "a unit changed": ({"health": {T: Health(True, True, 8.0, True, 3.0)}, "versions": loads((3, "schema_change", doubled()), *SAME)}, {"check": "schema_change", "told": "moved"}, "moved", None),
    "half a load": ({"health": {T: Health(True, True, 3.0, False)}, "versions": loads((3, "data_load", [r for r in rows() if r["order_id"] % 4 == 0]), *SAME)}, {"check": "partial_load", "told": "moved"}, "moved", None),
    "a check failed and the figure held": ({"health": {T: Health(True, True, 3.0, False)}, "versions": loads((3, "data_load", rows()), *SAME)}, {}, None, "data_load"),
    "stopped before the month was over": ({"health": {T: Health(True, False, 24.0 * 25)}, "versions": loads((24 * 25, "data_load", without_last(25)), (24 * 26, "data_load", without_last(26)))}, {"check": "freshness", "told": "yes"}, "yes", None),
    "stopped after the month was over": ({"health": {T: Health(True, False, 50.0)}, "versions": loads((50, "data_load", rows()), (74, "data_load", rows()), (98, "data_load", rows()))}, {}, None, None),
    # The damage is not the last thing that happened to the table.
    "half a load, then compacted": ({"health": flagged(2, False), "versions": loads((2, "metadata", quarter()), (5, "data_load", quarter()), *SAME)}, {"check": "partial_load", "told": "moved"}, "moved", None),
    "half a load, then the next load": ({"health": flagged(1, False), "versions": loads((1, "data_load", quarter()), (5, "data_load", quarter()), *SAME)}, {"check": "partial_load", "told": "moved"}, "moved", None),
    "a check that fails for the third day": ({"health": flagged(3, False), "versions": loads(*((h, "data_load", doubled()) for h in (3, 27, 51)), *((24 * k + 75, "data_load", rows()) for k in range(3)))}, {"check": "quality", "told": "moved"}, "moved", None),
    "a check that failed and only yesterday to compare with": ({"health": flagged(3, False), "versions": loads((3, "data_load", rows()), (27, "data_load", rows()))}, {"check": "quality", "told": "unknown"}, "unknown", None),
    "other figures, then compacted": ({"health": flagged(2.5), "versions": loads((2.5, "metadata", doubled()), (3, "data_load", doubled()), *SAME)}, {"check": "changed_just_before", "told": "moved", "age_hours": 3.0}, "moved", None),
    "other figures, loaded twice": ({"health": flagged(3), "versions": loads((3, "data_load", doubled()), (3.5, "data_load", doubled()), *SAME)}, {"check": "changed_just_before", "told": "moved"}, "moved", None),
    "a unit changed, then the next load": ({"health": flagged(5), "versions": loads((1, "data_load", doubled()), (5, "schema_change", doubled()), *SAME)}, {"check": "schema_change", "told": "moved"}, "moved", None),
    # The change is what put it right.
    "yesterday's bad load restored": ({"health": flagged(3), "versions": loads((3, "restore", rows()), (27, "data_load", doubled()), *SAME[1:])}, {}, None, "restore"),
    "yesterday's bad load loaded again": ({"health": flagged(3), "versions": loads((3, "schema_change", rows()), (27, "data_load", doubled()), *SAME[1:])}, {}, None, "schema_change"),
    "put right, and the check has not run again": ({"health": flagged(3, False), "versions": loads((3, "data_load", rows()), (27, "data_load", doubled()), *SAME[1:])}, {}, None, "data_load"),
    "restored to figures it never had here": ({"health": flagged(3), "versions": loads((3, "restore", doubled()), *SAME)}, {"check": "changed_just_before", "told": "moved"}, "moved", None),
    "it moves as much every day": ({"health": flagged(3), "versions": loads(*((24 * k + 3, "data_load", [{**r, "net": r["net"] * f} for r in rows()]) for k, f in enumerate((1.5, 1.2, 1.0))))}, {"check": "changed_just_before", "told": "unknown"}, "unknown", None),
    "changed, and nothing on record about it": ({"health": {T: Health(True, True, 3.0, True, 3.0)}, "versions": {T: [(AT - timedelta(hours=3), "data_load", rows())]}}, {"check": "changed_just_before", "told": "unknown"}, "unknown", None),
}


@pytest.mark.parametrize("name", CASES)
def test_a_table_is_blamed_only_when_it_moved_the_figure(store, cfg, name):
    change, expected, material, lead = CASES[name]
    found = ran(Lineage(), scene(store, cfg, None, 100.0, [right()], **change))
    sick = values(found, "source_unhealthy")
    assert [{k: {**s, "told": did(s)}[k] for k in expected} for s in sick] == ([expected] if expected else [])
    assert all(did(s) == material and s["asset"] == T and s["at_turn"] for s in sick)
    assert bool(values(found, "source_healthy")) is not bool(sick)
    assert [s["operation"] for s in values(found, "source_changed")] == ([lead] if lead else [])


@pytest.mark.parametrize("late_after, age, looked_at, window, sick", [
    (1.0, 24.0, 3.0, "this_month", True),                # called late an hour after the answer, and not loaded since
    (1.0, 0.5, 3.0, "this_month", False),                # the load that came after the answer is a new one
    (5.0, 24.0, 72.0, "this_month", False),              # days later any table that stopped since is late: looked at two hours after the answer, it was not
    (1.0, 24.0, 3.0, "last_month", False)])              # a period that was over long before misses nothing
def test_a_table_that_is_late_soon_after_the_answer_was_due_at_the_answer(store, cfg, late_after, age, looked_at, window, sick):
    sql = f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE o.sold_on >= DATE '{AT:%Y-%m}-01' AND o.status = 'paid' AND o.region = 'north'" if window == "this_month" else None
    ctx = scene(store, cfg, sql, 100.0, [right()])
    late = lambda asset, at: Health(True, util.parse_ts(at) < AT + timedelta(hours=late_after), age, True)      # noqa: E731
    ctx.platform.asset_health = late
    util.set_clock(AT + timedelta(hours=looked_at))
    try:
        found = ran(Lineage(), ctx)
    finally:
        util.set_clock(None)
    assert [(s["check"], s["at_turn"], s["material"]) for s in values(found, "source_unhealthy")] == ([("freshness", False, "unknown")] if sick else [])
    assert bool(values(found, "source_healthy")) is not sick and all(f.confidence < 0.7 for f in found if f.claim == "source_unhealthy")


CHAIN = [Edge(FEED, T, ["net", "gross", "sold_on", "status"]), Edge(LANDING, FEED, None), Edge(MEMO, T, ["remark"])]
STALE = Health(True, False, 24.0 * 25)


def test_the_daily_load_of_a_month_still_running_is_no_change_of_it(store, cfg):
    """This month so far: every load adds the day before. The days that were over by the load before are the same in both."""
    until = lambda d: [r for r in rows() if r["sold_on"] < d]  # noqa: E731
    day = AT.date()
    route = CertifiedRoute(T, "net", "sum", Interval(day.replace(day=1), day), {"status": "paid", "region": "north"}, "north", None, [], {T: ["order_id"]}, "metric_view", [], "sold_on")
    sql = f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE.replace('2025-08-01', day.isoformat()).replace('2025-07-01', day.replace(day=1).isoformat())}"
    versions = loads((3, "data_load", until(day)), (27, "data_load", until(day - timedelta(days=1))), (51, "data_load", until(day - timedelta(days=2))))
    found = ran(Lineage(), scene(store, cfg, sql, 5.0, [], route=route, versions=versions, health={T: Health(True, True, 3.0, True, 3.0)}))
    assert not values(found, "source_unhealthy") and values(found, "source_healthy")


def test_a_table_that_was_cited_and_fed_nothing_is_no_source(store, cfg):
    found = ran(Lineage(), scene(store, cfg, None, 100.0, [right()], turn={"cited_assets": [MEMO, T]}, health={MEMO: STALE}))
    assert not values(found, "source_unhealthy") and values(found, "source_healthy")[0]["assets"] == [T]
    assert [(e["subject"], e["outcome"]) for e in values(found, "experiment") if e["subject"] == MEMO] == [(MEMO, "refutes")]


def test_the_table_that_fills_another_column_is_no_source(store, cfg):
    found = ran(Lineage(), scene(store, cfg, None, 100.0, [right()], edges=CHAIN, health={MEMO: STALE}))
    assert not values(found, "source_unhealthy") and values(found, "source_healthy") == [{"assets": [T, FEED, LANDING], "depth": 2, "complete": True}]


def test_the_one_furthest_up_that_stopped_is_named(store, cfg):
    found = ran(Lineage(), scene(store, cfg, None, 100.0, [right()], edges=CHAIN, health={FEED: STALE, LANDING: STALE, T: STALE, MEMO: STALE},
                                 versions=loads((24 * 25, "data_load", without_last(25)), (24 * 26, "data_load", without_last(26)))))
    assert [(s["asset"], s["depth"], s["cited"], s["material"]) for s in values(found, "source_unhealthy")] == [(LANDING, 2, T, "yes")]


def test_with_no_lineage_and_an_unreadable_statement_every_cited_table_counts_and_nothing_is_complete(store, cfg):
    found = ran(Lineage(), scene(store, cfg, None, 100.0, [right()], turn={"sql": None, "cited_assets": [T, MEMO, OWN_AGENT]}, edges=None, health={MEMO: STALE}))
    assert [(s["asset"], s["material"]) for s in values(found, "source_unhealthy")] == [(MEMO, "unknown")]        # no figure of it was compared with another
    found = ran(Lineage(), scene(_clean(store), cfg, None, 100.0, [right()], edges=None))
    assert values(found, "source_healthy")[0]["complete"] is False


OWN_AGENT = "agent:sales"


def _clean(store):
    for t in ("turns", "cases", "findings"):
        for r in store.select(t):
            store.delete(t, {k: r[k] for k in ({"turns": "turn_id", "cases": "case_id", "findings": "finding_id"}[t],)})
    return store


def test_a_suspicion_nobody_could_test_is_left_to_a_person(store, cfg):
    """Rule set 1 needs no more than an unhealthy source to blame the data: what was not tested has to stay below the review threshold."""
    from rules import engine
    region = Edge("main.ref.regions", T, ["region"])
    for n, change in enumerate(({"turn": {"sql": None, "cited_assets": [T, MEMO]}, "edges": None, "health": {MEMO: STALE}},
                                {"edges": [region], "health": {region.upstream: Health(True, False, 24.0 * 40)}}, {"edges": [Edge(region.upstream, T, None)], "health": {region.upstream: Health(True, False, 24.0 * 40)}},
                                {"health": {T: Health(True, True, 3.0, False)}, "versions": loads((3, "data_load", rows()))})):
        found = ran(Lineage(), scene(_clean(store), cfg, None, RIGHT, [right()], **change))
        assert [s["material"] for s in values(found, "source_unhealthy")] == ["unknown"], n
        board = [{"claim": f.claim, "value": f.value, "confidence": f.confidence, "agent": "lineage"} for f in found] + [{"claim": c, "value": v, "confidence": p, "agent": a} for a, c, v, p in [right()]]
        for path in (None, "rules/challenger.yaml"):
            assert engine.decide(board, engine.load_rules(path))["needs_review"], (n, path)


def test_a_table_that_comes_once_a_week_is_not_late_after_nine_days(store, cfg):
    """Every table without a limit of its own has the default one of a day and a half. Its own loads say better."""
    region = "main.ref.regions"
    for age, step, late in ((24 * 9, 24 * 7, False), (24 * 12, 24 * 7, True), (24 * 9, 24, True)):
        versions = loads((8, "data_load", rows()), (32, "data_load", rows())) | loads(*((age + step * k, "data_load", []) for k in range(4)), table=region)
        found = ran(Lineage(), scene(_clean(store), cfg, None, RIGHT, [right()], edges=[Edge(region, T, None)], health={region: Health(True, False, float(age))}, versions=versions))
        assert [s["asset"] for s in values(found, "source_unhealthy")] == ([region] if late else []), (age, step)


def test_one_that_never_reached_the_answers_table_moved_nothing(store, cfg):
    """The feed was loaded with other figures an hour ago. The answer's table was last written before that."""
    feed = loads((1, "data_load", doubled()), (27, "data_load", rows()), table=FEED)
    for last, material in ((8, None), (0.5, "moved")):
        mine = loads((last, "data_load", rows() if last > 1 else doubled()), *SAME)
        ctx = scene(_clean(store), cfg, None, 100.0, [right()], edges=CHAIN[:1], health={FEED: Health(True, True, 1.0, True, 1.0)}, versions=mine | feed)
        found = ran(Lineage(), ctx)
        assert material or "value_as_of" not in {a[0] for a in ctx.platform.asked}          # and that takes no money to see
        assert [(s["asset"], did(s)) for s in values(found, "source_unhealthy")] == ([(FEED, material)] if material else [])


def _running(day):
    """This month up to a day, and a statement that asks for it."""
    first = day.replace(day=1)
    route = CertifiedRoute(T, "net", "sum", Interval(first, day), {"status": "paid", "region": "north"}, "north", None, [], {T: ["order_id"]}, "metric_view", [], "sold_on")
    return {"route": route}, f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE.replace('2025-08-01', day.isoformat()).replace('2025-07-01', first.isoformat())}"


def test_a_month_still_running_is_held_to_the_version_from_before_the_day_of_loads(store, cfg):
    """Three bad loads this morning, the first of them already holds the whole period: only yesterday's version shows it."""
    change, sql = _running(AT.date())
    versions = loads(*((h, "data_load", doubled()) for h in (1, 3, 5)), *((24 * k + 27, "data_load", without_last(k + 1)) for k in range(3)))
    found = ran(Lineage(), scene(store, cfg, sql, 100.0, [right()], health=flagged(1, False), versions=versions, **change))
    assert [did(s) for s in values(found, "source_unhealthy")] == ["moved"]


def test_a_failed_check_is_cleared_only_over_the_whole_period_and_more_than_a_day(store, cfg):
    change, sql = _running(AT.date())
    twice = lambda data: [{**r, "net": r["net"] * 1.4} for r in data]  # noqa: E731
    grown = loads(*((24 * k + 3, "data_load", without_last(k)) for k in range(4)))                                      # sound, and no older version has the last day
    mended = loads((1, "data_load", without_last(0)), (27, "data_load", twice(without_last(1))), (51, "data_load", without_last(2)))
    for versions, more in ((grown, change), (mended, change), (loads(*((h, "data_load", rows()) for h in (1, 2, 3))), {})):
        found = ran(Lineage(), scene(_clean(store), cfg, sql if more else None, 100.0, [right()], health=flagged(1, False), versions=versions, **more))
        assert [s["material"] for s in values(found, "source_unhealthy")] == ["unknown"]


def test_a_history_of_one_day_is_held_to_its_oldest_version(store, cfg):
    for versions, said in ((loads((3, "data_load", doubled()), (10, "data_load", rows())), "moved"), (loads((3, "data_load", doubled())), "unknown")):
        found = ran(Lineage(), scene(_clean(store), cfg, None, 100.0, [right()], health=flagged(3), versions=versions))
        assert [did(s) for s in values(found, "source_unhealthy")] == [said]


def test_the_figure_of_one_day_is_held_to_the_only_version_that_had_it(store, cfg):
    """Yesterday's sales, a load this morning and a changed unit after it. The version from the day before has nothing of yesterday."""
    day = AT.date()
    route = CertifiedRoute(T, "net", "sum", Interval(day - timedelta(days=1), day), {"status": "paid", "region": "north"}, "north", None, [], {T: ["order_id"]}, "metric_view", [], "sold_on")
    sql = f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE.replace('2025-08-01', day.isoformat()).replace('2025-07-01', (day - timedelta(days=1)).isoformat())}"
    versions = loads((3, "schema_change", doubled()), *((24 * k + 8, "data_load", without_last(k)) for k in range(3)))
    found = ran(Lineage(), scene(store, cfg, sql, 100.0, [right()], health=flagged(3), versions=versions, route=route))
    assert [(s["check"], did(s)) for s in values(found, "source_unhealthy")] == [("schema_change", "moved")]


def test_a_feed_that_is_on_time_and_left_a_hole_is_still_the_origin(store, cfg):
    """It comes once a week, and the month asked for goes on past its last load. The table it fills is loaded every day, with nothing new."""
    change, sql = _running(AT.date())
    versions = loads(*((24 * k + 8, "data_load", without_last(9)) for k in range(4))) | loads(*((24 * 7 * k + 24 * 9, "data_load", []) for k in range(4)), table=FEED)
    for closed, material in (([], "unknown"), (["2025-12-25"], "yes")):          # nine days without a sale may be a holiday, until somebody keeps a calendar
        cfg.data["freshness"] = {"closed_days": closed}
        found = ran(Lineage(), scene(_clean(store), cfg, sql, 100.0, [right()], edges=CHAIN[:1], health={FEED: Health(True, False, 24.0 * 9)}, versions=versions, **change))
        assert [(s["asset"], s["material"]) for s in values(found, "source_unhealthy")] == [(FEED, material)]


def test_the_state_of_a_table_that_is_not_certified_is_not_read_off_the_certified_one(store, cfg):
    """The answer came from a copy. The certified table has the same trouble, and says nothing about the copy."""
    sql = f"SELECT SUM(o.net) AS v FROM {OLD} AS o WHERE {WHERE}"
    stopped, moved = [(24 * 25, "data_load", without_last(25)), (24 * 26, "data_load", without_last(26))], [(3, "data_load", doubled()), *SAME]
    for h, events in ((STALE, stopped), (Health(True, True, 3.0, True, 3.0), moved), (Health(True, True, 3.0, False), moved)):
        found = ran(Lineage(), scene(_clean(store), cfg, sql, 100.0, [right()], turn={"cited_assets": [OLD]}, health={OLD: h}, versions=loads(*events) | loads(*events, table=OLD)))
        assert [(s["asset"], s["material"]) for s in values(found, "source_unhealthy")] == [(OLD, "unknown")]


def test_a_feed_nobody_could_test_or_that_stopped_later_does_not_clear_the_table_that_was_shown(store, cfg):
    region = "main.ref.regions"
    stopped = loads((24 * 25, "data_load", without_last(25)), (24 * 26, "data_load", without_last(26)))
    found = ran(Lineage(), scene(store, cfg, None, 100.0, [right()], edges=[Edge(region, T, None)], health={T: STALE, region: Health(True, False, 24.0 * 40)}, versions=stopped))
    assert {(s["asset"], s["material"]) for s in values(found, "source_unhealthy")} == {(T, "yes"), (region, "unknown")}
    found = ran(Lineage(), scene(_clean(store), cfg, None, 100.0, [right()], edges=[Edge(FEED, T, None)], health={T: STALE, FEED: Health(True, False, 24.0 * 20)}, versions=stopped))
    assert (T, "yes") in {(s["asset"], s["material"]) for s in values(found, "source_unhealthy")}          # the feed ran for five days more


def test_a_feed_nobody_looked_at_leaves_the_look_incomplete(store, cfg):
    for n in (11, 12, 20):
        feeds = [f"main.land.f{k}" for k in range(n)]
        found = ran(Lineage(), scene(_clean(store), cfg, None, 100.0, [right()], edges=[Edge(f, T, ["net"]) for f in feeds], health={f: Health(True, True, 8.0, True) for f in feeds}))
        assert values(found, "source_healthy")[0]["complete"] is (n < 12), n
    found = ran(Lineage(), scene(_clean(store), cfg, None, 100.0, [right()], edges=[Edge(FEED, T, ["net"])], health={FEED: Health()}))
    assert values(found, "source_healthy")[0]["complete"] is False           # and so does one whose state is not known


def test_stopped_loads_count_only_where_they_left_a_hole(store, cfg):
    """No row for the days after the last load says nothing where those weekdays never have one, and rows that did come clear the age."""
    weekdays = lambda data: [r for r in data if r["sold_on"].weekday() < 5]  # noqa: E731
    cfg.data["freshness"] = {"closed_days": ["2025-12-25"]}
    sunday = AT.replace(day=3)               # 3 August 2025 is a Sunday; the figure is of the month up to it
    def scenario(data, age, until):
        route = CertifiedRoute(T, "net", "sum", Interval(until.replace(day=1) - timedelta(days=31), until), {"status": "paid", "region": "north"}, "north", None, [], {T: ["order_id"]}, "metric_view", [], "sold_on")
        sql = f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE.replace('2025-07-01', route.window.start.isoformat()).replace('2025-08-01', until.isoformat())}"
        return ran(Lineage(), scene(_clean(store), cfg, sql, 5.0, [right()], route=route, health={T: Health(True, False, age)}, versions={T: [(AT - timedelta(hours=age), "data_load", data)]}))
    friday, monday = AT - timedelta(days=13), (sunday + timedelta(days=1)).date()
    age = (AT - friday).total_seconds() / 3600
    for keep, material in ((lambda data: data, "yes"), (weekdays, "unknown")):
        found = scenario(keep([r for r in rows() if r["sold_on"] <= friday.date()]), age, monday)
        assert [s["material"] for s in values(found, "source_unhealthy")] == [material]
    assert [s["material"] for s in values(scenario(rows(), age, monday), "source_unhealthy")] == ["unknown"]


@pytest.mark.parametrize("fed, closed, days, material", [
    (None, [], 4, "unknown"),                                       # a long weekend, or a load that broke: nothing tells
    (None, [], 20, "yes"),                                          # no holiday lasts that long
    (26.0 + 24 * 3, [], 4, "unknown"),                              # the feed stopped with it
    (5.0, [], 4, "yes"),                                            # the feed went on, and this table did not take it
    (80.0, [], 4, "unknown"),                                       # the feed had one more load on the evening the business closed, and none on a day that is missing
    (None, "all", 4, None),                                         # the calendar says it was closed: nothing is missing
    (None, "all but one", 4, "yes"),                                # open on one of these days, and nothing of that day is there
    (None, ["2024-08-11", "2024-08-12"], 4, "unknown")])            # last year's calendar says nothing about this year
def test_a_business_that_was_closed_looks_like_loads_that_stopped(store, cfg, fed, closed, days, material):
    last = AT.date() - timedelta(days=days)
    gone = [str(last + timedelta(days=n)) for n in range(1, days)]
    cfg.data["freshness"] = {"closed_days": {"all": gone, "all but one": gone[:-1]}.get(closed, closed) if isinstance(closed, str) else closed}
    change, sql = _running(AT.date())
    if days > AT.day:
        change, sql = {"route": _until(AT.date())}, f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE.replace('2025-08-01', str(AT.date())).replace('2025-07-01', str(AT.date() - timedelta(days=31)))}"
    held = [r for r in rows() if r["sold_on"] <= last]
    hours = 24.0 * days
    found = ran(Lineage(), scene(store, cfg, sql, 100.0, [right()], edges=CHAIN[:1], health={T: Health(True, False, hours), FEED: Health(True, True, fed) if fed else Health(True, True, None)},
                                 versions=loads(*((hours + 24 * k, "data_load", held) for k in range(4))), **change))
    assert [(s["asset"], s["material"]) for s in values(found, "source_unhealthy")] == ([(T, material)] if material else [])


def test_a_calendar_of_the_new_year_says_nothing_about_the_old_one():
    """Closed from Christmas to the first working day. The calendar in the settings starts with January, so the days in December are not told."""
    from datetime import date
    look = object.__new__(lineage._Look)
    for shut, known in (([], False), (["2026-01-01"], False), (["2025-12-25"], False), (["2025-12-25", "2026-01-01"], True)):
        look._shut = set(shut)
        assert look._told(Interval(date(2025, 12, 25), date(2026, 1, 3))) is known
        assert look._told(Interval(date(2025, 12, 25), date(2026, 1, 1))) is ("2025-12-25" in shut), "the day a period ends on is not part of it"


@pytest.mark.parametrize("others, material", [(False, "yes"), (True, "unknown")])
def test_a_quiet_day_of_a_small_group_is_not_a_load_that_stopped(store, cfg, others, material):
    """A table that feeds this one stopped and another went on. North has no rows since. Where the other regions have some, the loads went on, and north may have had quiet days."""
    last = AT.date() - timedelta(days=4)
    change, sql = _running(AT.date())
    held = [r for r in rows() if r["sold_on"] <= last or others and r["region"] != "north"]
    found = ran(Lineage(), scene(store, cfg, sql, 100.0, [right()], edges=CHAIN[:1], health={T: Health(True, False, 96.0), FEED: Health(True, True, 5.0)},
                                 versions=loads(*((96 + 24 * k, "data_load", held) for k in range(4))), **change))
    assert [(s["asset"], s["material"]) for s in values(found, "source_unhealthy")] == [(T, material)]


def test_a_rate_that_cannot_be_asked_for_still_shows_a_hole_by_its_rows(store, cfg):
    route = CertifiedRoute(T, "status", "share_paid", JULY, {"region": "north"}, "north", None, [], {T: ["order_id"]}, "metric_view", [], "sold_on")
    found = ran(Lineage(), scene(store, cfg, "SELECT", 100.0, [right()], route=route, health={T: STALE}, versions=loads((24 * 25, "data_load", without_last(25)))))
    assert [s["material"] for s in values(found, "source_unhealthy")] == ["yes"]


def test_a_rate_is_asked_for_by_two_counts_where_it_has_no_query_of_its_own(store, cfg):
    """A load turned half of the paid orders into refunds. The number of rows is the same, the share of paid ones is not."""
    bad = [{**r, "status": "refunded"} if r["order_id"] % 2 else r for r in rows()]
    for now, material in ((bad, ["moved"]), (rows(), [])):
        found = ran(Lineage(), scene(_clean(store), cfg, SHARE.format("paid"), 100.0, [right()], route=PAID, health=flagged(3), versions=loads((3, "data_load", now), *SAME)))
        assert [did(s) for s in values(found, "source_unhealthy")] == material


@pytest.mark.parametrize("damage,answer,material", [(True, "late", "moved"), (False, "late", "no"), (True, "paid", "no")])
def test_a_rate_that_counts_another_value_is_asked_for_by_its_own(store, cfg, monkeypatch, damage, answer, material):
    """Late orders were loaded as refunded. The certified rate counts the paid ones and is what it was. The answer counted the late ones."""
    before = [{**r, "status": "late"} if r["order_id"] % 5 == 1 else r for r in rows()]
    now = [{**r, "status": "refunded"} if damage and r["status"] == "late" and r["order_id"] % 2 else r for r in before]
    told, rate = Company._told, lambda data, s, w: 100.0 * total(data, spec(measure="*", aggregate="count", window=w, filters={"status": s, "region": "north"})) / total(data, spec(measure="*", aggregate="count", window=w, filters={"region": "north"}))
    monkeypatch.setattr(Company, "_told", lambda self, data, s: Verified(rate(data, "paid", s.window), cost=0.02) if s.aggregate == "rate" else told(self, data, s))
    given = rate(now, answer, JULY)
    found = ran(Lineage(), scene(_clean(store), cfg, SHARE.format(answer), given, [right()], route=PAID, health=flagged(3), versions=loads((3, "data_load", now), (30, "data_load", before), (54, "data_load", before))))
    assert ([did(v) for v in values(found, "source_unhealthy")] or ["no"]) == [material]


def test_with_no_certified_route_the_figure_of_the_statement_itself_is_asked_for_again(store, cfg):
    nobody = QuestionContext("net_sales", has_definition_page=True, variants=[])
    for now, material in ((doubled(), ["moved"]), (rows(), [])):
        found = ran(Lineage(), scene(_clean(store), cfg, None, 100.0, [right()], route=None, context=nobody, health=flagged(3), versions=loads((3, "data_load", now), *SAME)))
        assert [did(s) for s in values(found, "source_unhealthy")] == material


def test_where_the_dates_have_two_readings_the_certified_one_is_tested(store, cfg):
    """Up to midnight of the 31st is the whole of that day in a column of dates, and none of it in a column of times. The certified period
    ends before it, so a load that damaged the 31st alone did not move the figure. A load that damaged the 30th did."""
    last = JULY.end - timedelta(1)
    route = CertifiedRoute(T, "net", "sum", Interval(JULY.start, last), {"status": "paid", "region": "north"}, "north", None, [], {T: ["order_id"]}, "metric_view", [], "sold_on")
    sql = f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE o.sold_on >= '2025-07-01' AND o.sold_on <= '2025-07-31' AND o.status = 'paid' AND o.region = 'north'"
    for day, moved in ((last, False), (last - timedelta(1), True)):
        bad = [{**r, "net": 90 * r["net"]} if r["sold_on"] == day else r for r in rows()]
        found = ran(Lineage(), scene(_clean(store), cfg, sql, 100.0, [right()], route=route, health=flagged(3), versions=loads((3, "data_load", bad), *SAME)))
        assert ([did(s) for s in values(found, "source_unhealthy")] == ["moved"]) is moved, day


def test_a_label_is_tested_over_the_days_the_certified_route_gives_it(store, cfg):
    """The company's second quarter is May to July, and the settings say April to June. Only July was damaged."""
    window = Interval(AT.date().replace(month=5, day=1), JULY.end)
    route = CertifiedRoute(T, "net", "sum", window, {"status": "paid", "region": "north"}, "north", None, [], {T: ["order_id"]}, "metric_view", [], "sold_on")
    sql = f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE o.period = 'last_quarter' AND o.status = 'paid' AND o.region = 'north'"
    bad = [{**r, "net": 3 * r["net"]} if r["sold_on"] >= JULY.start else r for r in rows()]
    asked = QuestionContext("net_sales", has_definition_page=True, window="last_quarter", variants=[])
    found = ran(Lineage(), scene(store, cfg, sql, 100.0, [right()], route=route, context=asked, health=flagged(3), versions=loads((3, "data_load", bad), *SAME)))
    assert [did(s) for s in values(found, "source_unhealthy")] == ["moved"]


def test_a_late_correction_is_looked_for_only_where_two_versions_can_tell(store, cfg):
    """July was over before the last load. Did the last loads still move it?"""
    for change, material in ((rows(), None), (doubled(), "unknown")):
        found = ran(Lineage(), scene(_clean(store), cfg, None, 100.0, [right()], health={T: Health(True, False, 60.0)}, versions=loads((60, "data_load", change), (84, "data_load", change), (120, "data_load", rows()))))
        assert [s["material"] for s in values(found, "source_unhealthy")] == ([material] if material else [])
    late = AT.replace(day=1, hour=6)          # the last load came on the first of August, six hours after the month was over: there is no version to hold it against
    found = ran(Lineage(), scene(_clean(store), cfg, None, 100.0, [right()], health={T: Health(True, False, (AT - late).total_seconds() / 3600)}, versions={T: [(late, "data_load", rows())]}, route=_until(late.date())))
    assert [s["material"] for s in values(found, "source_unhealthy")] == ["unknown"]


def test_days_that_are_missing_and_nobody_asked_for_are_no_fault_of_the_table(store, cfg):
    """Loads stopped after the month that was asked for. The statement reads on to today and finds nothing there: the wrong period is the cause, and the month itself is whole."""
    sql = f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE}".replace("DATE '2025-08-01'", "DATE '2025-08-13'")
    at = {"health": {T: Health(True, False, 74.0)}, "versions": loads(*((h, "data_load", without_last(h // 24)) for h in (74, 98, 122)))}
    found = ran(Lineage(), scene(store, cfg, sql, 5.0, [right()], **at))
    assert not values(found, "source_unhealthy") and values(found, "source_healthy")


def _until(day):
    return CertifiedRoute(T, "net", "sum", Interval(day - timedelta(days=31), day), {"status": "paid", "region": "north"}, "north", None, [], {T: ["order_id"]}, "metric_view", [], "sold_on")


HISTORIES = 3000 if os.environ.get("ARBITER_DEEP") else 300


def _history(r: random.Random):
    """A table that was sound at the start: some daily or hourly loads, one bad change somewhere, routine operations around it,
    and sometimes a repair. Returns its versions (newest first), its health, and whether what it holds at the end is right."""
    step, n = r.choice((1, 6, 24)), r.randint(4, 9)
    good, bad = rows(), {"times": doubled(), "part": quarter(), "twice": rows() + rows()}[r.choice(("times", "part", "twice"))]
    start = r.uniform(0.5, 6)
    at = [start + step * (k + r.uniform(0, 0.4)) for k in range(n)]    # hours before the answer, newest first
    broke, fixed = r.choice((None, *range(n - 2))), None
    if broke is not None and broke > 0 and r.random() < 0.4:
        fixed = r.randrange(broke)
    sick = lambda k: broke is not None and k <= broke and not (fixed is not None and k <= fixed)  # noqa: E731
    out = [(at[k], "restore" if k == fixed and r.random() < 0.5 else r.choice(("data_load", "schema_change")) if k == broke else "data_load", bad if sick(k) else good) for k in range(n)]
    if r.random() < 0.5:
        out.append((r.uniform(0.1, at[-1]), "metadata", None))
    out.sort(key=lambda e: e[0])
    out = [(h, op, data if data is not None else next(d for a, o, d in out[k:] if d is not None)) for k, (h, op, data) in enumerate(out)]
    how = r.choice(("quality", "change"))
    failed = broke is not None and (sick(0) or r.random() < 0.3)       # a check that has not run again since the repair
    last = next((h for h, op, _ in out if op != "data_load"), out[0][0])
    health = Health(True, True, out[0][0], not failed) if how == "quality" else Health(True, True, out[0][0], True, last)
    return out, health, sick(0), (step, n, broke, fixed, how, len(bad), tuple(op for _, op, _ in out))


def test_generated_histories_blame_a_table_only_for_what_it_holds_now(store, cfg):
    """HISTORIES histories against what was planted, more than two in three of them different: damage at any depth, buried under later loads and OPTIMIZE, repaired or not."""
    seen, said = set(), {"moved": 0, "unknown": 0, None: 0}
    for seed in range(HISTORIES):
        versions, health, sick, shape = _history(random.Random(seed))
        found = ran(Lineage(), scene(_clean(store), cfg, None, 100.0, [right()], health={T: health}, versions=loads(*versions)))
        material = next((did(s) for s in values(found, "source_unhealthy")), None)
        assert material != "moved" or sick, (seed, shape)
        assert material != "yes", (seed, shape)             # the same history is what a correction made on purpose leaves behind
        assert material is not None or not (sick and health.quality_ok is False), (seed, shape)        # a check failed and the table does hold it
        seen.add(shape)
        said[material] += 1
    assert len(seen) > 0.6 * HISTORIES and said["moved"] > 0.2 * HISTORIES and said["unknown"] < 0.25 * HISTORIES, (len(seen), said)


def test_what_cannot_be_looked_at_is_said_and_never_called_healthy(store, cfg):
    found = ran(Lineage(), scene(store, cfg, f"SELECT SUM(o.net) AS v FROM main.dark.orders AS o WHERE {WHERE}", 100.0, [right()], gapped=[{"what": "lineage", "reason": "no_access"}, {"what": "nonsense", "reason": "x"}]))
    assert values(found, "source_unknown") == [{"asset": "main.dark.orders", "reason": "no_history"}]
    assert values(found, "could_not_check") == [{"what": "lineage", "reason": "no_access"}] and not values(found, "source_healthy")


@pytest.mark.parametrize("call", ["asset_health", "history", "lineage", "value_as_of"])
def test_an_outage_reaches_the_caller_and_is_never_read_as_healthy(store, cfg, call):
    with pytest.raises(Unavailable):
        Lineage().run(scene(store, cfg, None, 100.0, [right()], health={T: Health(True, True, 3.0, True, 3.0)}, versions=loads((3, "data_load", doubled()), *SAME), away={call}))


def test_a_dear_platform_leaves_material_unknown_and_the_cap_unbroken(store, cfg):
    found = ran(Lineage(), scene(store, cfg, None, 100.0, [right()], health={T: Health(True, True, 3.0, True, 3.0)}, versions=loads((3, "data_load", doubled()), *SAME), cost=0.29))
    assert [s["material"] for s in values(found, "source_unhealthy")] == ["unknown"]


def _graph(r: random.Random):
    """A tree of up to three levels above the figure's table. One table on the way that feeds the figure stopped, and
    everything below it with it; other tables are as old and feed something else, or nothing."""
    feeds, level, edges, n = {T: 0}, [T], [], 0
    for depth in range(1, r.randint(1, 3) + 1):
        above = []
        for down in level:
            for _ in range(r.randint(1, 2)):
                n += 1
                up = f"main.g.t{n}"
                feeds[up], _ = depth, above.append(up)
                edges.append(Edge(up, down, r.choice([None, ["net"], ["net", "remark"], ["sold_on"]]) if depth == 1 else r.choice([None, ["a"]])))
        level = above
    origin = r.choice(list(feeds))
    below = {origin}
    for _ in range(3):
        below |= {e.downstream for e in edges if e.upstream in below}
    decoys = []
    for _ in range(r.randint(1, 4)):
        n += 1
        decoys.append(f"main.d.t{n}")
        kind = r.randrange(3)
        if kind == 0:
            edges.append(Edge(decoys[-1], T, ["remark"]))                    # fills a column the figure does not use
        elif kind == 1:
            edges.append(Edge(r.choice(list(feeds)), decoys[-1], ["net"]))    # is fed by the same tables, and feeds nothing here
    r.shuffle(edges)
    return feeds, edges, origin, below, decoys


def test_generated_graphs_name_the_origin_and_never_a_table_that_does_not_feed_the_figure(store, cfg):
    """GRAPHS generated graphs, about nine in ten of them different: shape, position of the fault, columns on the edges, and one to four decoys that are as stale."""
    shapes, named, deep = set(), 0, set()
    for seed in range(GRAPHS):
        r = random.Random(seed)
        feeds, edges, origin, below, decoys = _graph(r)
        health = {a: Health(True, True, 8.0, True) for a in feeds} | {a: STALE for a in {*below, *decoys}}
        cited = [T, *(d for d in decoys if r.random() < 0.5)]
        found = ran(Lineage(), scene(_clean(store), cfg, None, 100.0, [right()], turn={"cited_assets": cited}, edges=edges, health=health,
                                     versions=loads((24 * 25, "data_load", without_last(25)), (24 * 26, "data_load", without_last(26)))))
        sick = [s["asset"] for s in values(found, "source_unhealthy")]
        assert not set(sick) & set(decoys), seed
        assert sick or len(feeds) > 12 and not values(found, "source_healthy")[0]["complete"], seed
        if len(feeds) <= 12:                 # the agent looks at twelve tables at most
            assert sick == [origin], seed
            named, deep = named + 1, deep | {feeds[origin]}
        shapes.add((tuple(sorted((e.upstream, e.downstream, str(e.columns)) for e in edges)), origin))
    assert len(shapes) > 0.85 * GRAPHS and named > 0.7 * GRAPHS and deep == {0, 1, 2, 3}
