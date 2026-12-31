"""Lineage: health as of the turn, three levels up, a reload told from a change that moved the figure. Invented data only."""
import os
import random
from datetime import timedelta

import pytest

from agents.lineage.agent import Lineage
from core.platform import CertifiedRoute, Edge, Health, Interval, Unavailable
from test_b2_figures import AT, FEED, LANDING, MEMO, T, WHERE, ran, right, rows, scene, values

GRAPHS = 2000 if os.environ.get("ARBITER_DEEP") else 150


def loads(*events, table=T):
    """Versions, newest first: (hours before the turn, operation, rows)."""
    return {table: [(AT - timedelta(hours=h), op, r) for h, op, r in events]}


def without_last(days):
    last = AT.date() - timedelta(days=days)
    return [r for r in rows() if r["sold_on"] < last]


def doubled():
    return [{**r, "net": r["net"] * 1.4} for r in rows()]


SAME = [(24 * k + 27, "data_load", rows()) for k in range(4)]
CASES = {      # what happened to the certified table -> (the unhealthy source expected, material, the lead expected)
    "nothing": ({}, {}, None, None),
    "compacted": ({"health": {T: Health(True, True, 8.0, True, 3.0)}, "versions": loads((3, "metadata", rows()), *SAME)}, {}, None, "metadata"),
    "reloaded with the same rows": ({"health": {T: Health(True, True, 3.0, True, 3.0)}, "versions": loads((3, "data_load", rows()), *SAME)}, {}, None, "data_load"),
    "a column added": ({"health": {T: Health(True, True, 8.0, True, 3.0)}, "versions": loads((3, "schema_change", rows()), *SAME)}, {}, None, "schema_change"),
    "reloaded with other figures": ({"health": {T: Health(True, True, 3.0, True, 3.0)}, "versions": loads((3, "data_load", doubled()), *SAME)}, {"check": "changed_just_before", "material": "yes"}, "yes", None),
    "a unit changed": ({"health": {T: Health(True, True, 8.0, True, 3.0)}, "versions": loads((3, "schema_change", doubled()), *SAME)}, {"check": "schema_change", "material": "yes"}, "yes", None),
    "half a load": ({"health": {T: Health(True, True, 3.0, False)}, "versions": loads((3, "data_load", [r for r in rows() if r["order_id"] % 4 == 0]), *SAME)}, {"check": "partial_load", "material": "yes"}, "yes", None),
    "a check failed and the figure held": ({"health": {T: Health(True, True, 3.0, False)}, "versions": loads((3, "data_load", rows()), *SAME)}, {}, None, "data_load"),
    "stopped before the month was over": ({"health": {T: Health(True, False, 24.0 * 25)}, "versions": loads((24 * 25, "data_load", without_last(25)), (24 * 26, "data_load", without_last(26)))}, {"check": "freshness", "material": "yes"}, "yes", None),
    "stopped after the month was over": ({"health": {T: Health(True, False, 50.0)}, "versions": loads((50, "data_load", rows()), (74, "data_load", rows()), (98, "data_load", rows()))}, {}, None, None),
    "changed, and nothing on record about it": ({"health": {T: Health(True, True, 3.0, True, 3.0)}, "versions": {T: [(AT - timedelta(hours=3), "data_load", rows())]}}, {"check": "changed_just_before", "material": "unknown"}, "unknown", None),
}


@pytest.mark.parametrize("name", CASES)
def test_a_table_is_blamed_only_when_it_moved_the_figure(store, cfg, name):
    change, expected, material, lead = CASES[name]
    found = ran(Lineage(), scene(store, cfg, None, 100.0, [right()], **change))
    sick = values(found, "source_unhealthy")
    assert [{k: s[k] for k in expected} for s in sick] == ([expected] if expected else [])
    assert all(s["material"] == material and s["asset"] == T and s["at_turn"] for s in sick)
    assert bool(values(found, "source_healthy")) is not bool(sick)
    assert [s["operation"] for s in values(found, "source_changed")] == ([lead] if lead else [])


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
    assert [(s["asset"], s["material"]) for s in values(found, "source_unhealthy")] == [(MEMO, "yes")]
    found = ran(Lineage(), scene(_clean(store), cfg, None, 100.0, [right()], edges=None))
    assert values(found, "source_healthy")[0]["complete"] is False


OWN_AGENT = "agent:sales"


def _clean(store):
    for t in ("turns", "cases", "findings"):
        for r in store.select(t):
            store.delete(t, {k: r[k] for k in ({"turns": "turn_id", "cases": "case_id", "findings": "finding_id"}[t],)})
    return store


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
        if len(feeds) <= 11:                 # the agent looks at twelve tables at most
            assert sick == [origin], seed
            named, deep = named + 1, deep | {feeds[origin]}
        shapes.add((tuple(sorted((e.upstream, e.downstream, str(e.columns)) for e in edges)), origin))
    assert len(shapes) > 0.85 * GRAPHS and named > 0.7 * GRAPHS and deep == {0, 1, 2, 3}
