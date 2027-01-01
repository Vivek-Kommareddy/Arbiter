"""Repairer: one clause at a time, the gap split into parts that add up, matches by chance counted and never a cause.
Invented data only."""
import itertools
import os
import random
from datetime import date

import pytest

from agents.repairer.agent import Repairer
from core.platform import Interval, Unavailable
from tests.investigators.test_b2_figures import AT, JULY, JUNE, OLD, RIGHT, STATEMENTS, T, WHERE, ran, rows, scene, spec, total, values, wrong

MIXES = 2000 if os.environ.get("ARBITER_DEEP") else 200


def _again(store):
    store.delete("turns", {"turn_id": "t1"}), store.delete("cases", {"case_id": "case1"}), store.delete("findings", {"case_id": "case1"})


def parts(found):
    return {v["part"]: v["share"] for v in values(found, "gap_part")}


@pytest.mark.parametrize("name", [n for n in STATEMENTS if n != "as certified"])
def test_one_wrong_clause_is_the_one_repair_and_the_whole_gap(store, cfg, name):
    sql, change = STATEMENTS[name]
    told, clause = total(rows(), spec(**change)), {"filters": "filter"}.get(next(iter(change)), next(iter(change)))
    found = ran(Repairer(), scene(store, cfg, sql, told, [wrong(told)]))
    assert values(found, "minimal_repair") == [{"clause": clause, "matches": True, "value": RIGHT, "target": RIGHT, "alternatives": 1}]
    assert parts(found) == {clause: 1.0, "unexplained": 0.0} and not values(found, "no_single_repair")


def test_two_changes_that_account_for_the_gap_together_are_not_an_open_question(store, cfg):
    sql = STATEMENTS["gross"][0].replace("2025-07", "2025-06").replace("2025-08", "2025-07")
    told = total(rows(), spec(measure="gross", window=JUNE))
    for answer, tried in ((told, []), (told * 0.5, [{"tried": 2}])):
        _again(store)
        found = ran(Repairer(), scene(store, cfg, sql, answer, [wrong(answer)]))
        assert not [v for v in values(found, "minimal_repair") if v["matches"]] and values(found, "no_single_repair") == tried


PERIODS = {"july": (JULY, "o.sold_on >= DATE '2025-07-01' AND o.sold_on < DATE '2025-08-01'"),
           "june": (JUNE, "o.sold_on >= DATE '2025-06-01' AND o.sold_on < DATE '2025-07-01'"),
           "part": (Interval(date(2025, 7, 1), date(2025, 7, 20)), "o.sold_on >= DATE '2025-07-01' AND o.sold_on < DATE '2025-07-20'"),
           "quarter": (Interval(date(2025, 5, 1), date(2025, 8, 1)), "o.sold_on >= DATE '2025-05-01' AND o.sold_on < DATE '2025-08-01'")}
FILTERS = [({"status": "paid", "region": "north"}, "o.status = 'paid' AND o.region = 'north'"), ({"region": "north"}, "o.region = 'north'"), ({"status": "paid"}, "o.status = 'paid'"), ({"status": "paid", "region": "west"}, "o.status = 'paid' AND o.region = 'west'")]
GRID = [(m, a, w, f, j) for m, a, w, f, j in itertools.product(("net", "gross"), ("sum", "avg"), PERIODS, range(len(FILTERS)), (False, True)) if (m, a, w, f, j) != ("net", "sum", "july", 0, False)]


def test_the_parts_add_up_to_the_gap_and_what_the_statement_does_not_explain_is_stated(store, cfg):
    """Every mix of two measures, two ways to add up, four periods, four filters and a join: 127 different statements, each with
    an answer the statement gives or one that is off by a random amount. MIXES draws; 200 by default covers most of them."""
    r, seen, single = random.Random(4), set(), 0
    for _ in range(MIXES):
        m, a, w, f, j = pick = r.choice(GRID)
        off = r.choice([0.0, 0.0, r.uniform(-0.6, 0.9)])
        told = total(rows(), spec(measure=m, aggregate=a, window=PERIODS[w][0], filters=FILTERS[f][0], join={"on": {}} if j else None))
        answer = round(told * (1 + off), 4)
        if abs(answer - RIGHT) <= 0.02 * max(answer, RIGHT):
            continue
        _again(store)
        found = ran(Repairer(), scene(store, cfg, f"SELECT {a.upper()}(o.{m}) AS v FROM {T} AS o {'JOIN main.sales.order_lines AS l ON l.order_id = o.order_id' if j else ''} WHERE {PERIODS[w][1]} AND {FILTERS[f][1]}", answer, [wrong(answer)]))
        gap = {v["part"]: v["value"] for v in values(found, "gap_part")}
        assert sum(gap.values()) == pytest.approx(answer - RIGHT, abs=1e-2) and gap["unexplained"] == pytest.approx(answer - told, abs=1e-3)
        assert sum(parts(found).values()) == pytest.approx(1, abs=1e-2)
        fits = [v for v in values(found, "minimal_repair") if v["matches"]]
        assert all(v["alternatives"] == len(fits) for v in values(found, "minimal_repair"))
        single += len(fits) == 1
        seen.add((pick, off == 0))
    assert len(seen) > min(100, MIXES // 3) and single


def test_two_changes_that_each_give_the_figure_are_counted_and_nothing_is_named(store, cfg):
    """The trap: gross in June happens to be net in July when either is put right. Both are reported, with two alternatives."""
    def row(n, day, net, gross):
        return {"order_id": n, "sold_on": day, "region": "north", "status": "paid", "net": net, "gross": gross}
    data = [row(1, date(2025, 7, 3), 100.0, 100.0), row(2, date(2025, 6, 3), 100.0, 300.0)]      # July: 100 and 100. June: 100 and 300
    sql = f"SELECT SUM(o.gross) AS v FROM {T} AS o WHERE {WHERE.replace('2025-07', '2025-06').replace('2025-08', '2025-07')}"
    found = ran(Repairer(), scene(store, cfg, sql, 300.0, [wrong(300.0, 100.0)], versions={T: [(AT.replace(month=1), "data_load", data)]}))
    assert [(v["clause"], v["matches"], v["alternatives"]) for v in values(found, "minimal_repair")] == [("window", True, 2), ("measure", True, 2)] or \
        [(v["clause"], v["matches"], v["alternatives"]) for v in values(found, "minimal_repair")] == [("measure", True, 2), ("window", True, 2)]
    assert parts(found) == {"measure": 0.5, "window": 0.5, "unexplained": 0.0}
    from core import reasoning
    assert "repair" not in reasoning.observe([{"agent": "repairer", "claim": f.claim, "value": f.value, "confidence": f.confidence} for f in found])


def test_what_no_certified_figure_can_show_stays_unexplained(store, cfg):
    found = ran(Repairer(), scene(store, cfg, None, RIGHT * 0.6, [wrong(RIGHT * 0.6)]))              # the statement is as certified: a row filter, or a unit
    assert parts(found) == {"unexplained": 1.0} and values(found, "no_single_repair") == [{"tried": 0}]
    _again(store)
    sql = f"SELECT SUM(v) AS s FROM (SELECT o.net AS v FROM {T} AS o WHERE {WHERE} LIMIT 10) AS x"
    assert parts(ran(Repairer(), scene(store, cfg, sql, 900.0, [wrong(900.0)]))) == {"unexplained": 1.0}
    _again(store)
    found = ran(Repairer(), scene(store, cfg, STATEMENTS["the month before"][0].replace(T, OLD), 900.0, [wrong(900.0)]))
    june = total(rows(), spec(window=JUNE))
    assert [(v["clause"], v["matches"]) for v in values(found, "minimal_repair")] == [("window", False), ("source", False)]
    assert parts(found)["unexplained"] == pytest.approx((900 - june) / (900 - RIGHT), abs=1e-3)


def test_the_right_table_is_the_repair_when_nothing_else_differs(store, cfg):
    found = ran(Repairer(), scene(store, cfg, STATEMENTS["as certified"][0].replace(T, OLD), 900.0, [wrong(900.0)]))
    assert values(found, "minimal_repair") == [{"clause": "source", "matches": True, "value": RIGHT, "target": RIGHT, "alternatives": 1}] and not values(found, "no_single_repair")


def test_a_checker_that_disagrees_with_the_certified_source_is_shown(store, cfg):
    found = ran(Repairer(), scene(store, cfg, None, RIGHT, [wrong(RIGHT, RIGHT * 1.3)]))
    assert [(v["outcome"], v["value"]) for v in values(found, "experiment")] == [("refutes", RIGHT)] and not values(found, "minimal_repair") and not values(found, "gap_part")


def test_no_route_no_answer_no_reach_and_no_money(store, cfg):
    assert values(ran(Repairer(), scene(store, cfg, None, 5.0)), "skipped") == [{"reason": "not_applicable"}]
    for change in ({"route": None}, {"versions": {}}):
        _again(store)
        found = ran(Repairer(), scene(store, cfg, STATEMENTS["gross"][0], 5.0, [wrong(5.0)], **change))
        assert values(found, "could_not_check")[0]["what"] == "route" and len(found) == 1
    _again(store)
    with pytest.raises(Unavailable):
        Repairer().run(scene(store, cfg, STATEMENTS["gross"][0], 5.0, [wrong(5.0)], away={"recompute"}))
    _again(store)
    sql = f"SELECT AVG(o.gross) AS v FROM {T} AS o WHERE {PERIODS['june'][1]} AND o.region = 'west'"
    ctx = scene(store, cfg, sql, total(rows(), spec(measure="gross", aggregate="avg", window=JUNE, filters={"region": "west"})), [wrong(5.0)], cost=0.3)
    found = ran(Repairer(), ctx)                # three figures and no more: what could not be asked for is not claimed
    assert len([a for a in ctx.platform.asked if a[0] == "recompute"]) <= 3
    assert sum(parts(found).values()) == pytest.approx(1, abs=1e-2)
