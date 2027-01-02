"""The Reconciler: definitions, arithmetic, the SQL and a second route, each held against both figures."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import pytest

from agents.forensic.agent import Forensic
from agents.reconciler.agent import ADDS_UP, Reconciler, _pieces
from agents.verifier.agent import Verifier
from core.platform import Definition, Interval, QuestionContext, Unavailable, Variant, Verified
from tests.investigators.b1_desk import SQL, TABLE, desk, recomputes, route, run

R = Reconciler()
TWO = [Definition("net_revenue", TABLE, "net_amount", "sum", "sales", True), Definition("gross_revenue", TABLE, "gross_amount", "sum", "finance", False)]
KNOWN2 = QuestionContext("net_revenue", window="last_month", certified_definitions=2)


def work(*, answer=1000.0, check=1000.0, sql=SQL, **more):
    """The board as it stands when the Reconciler's turn comes: Verifier and Forensic have run."""
    c = desk(f"Net revenue last month was ${answer:,.2f}.", sql=sql, **{"path": route(), "check": Verified(check, "sim", None, 0.1), "figures": {"net_amount": 1000.0, "gross_amount": 1500.0}, **more})
    run(Verifier(), c), run(Forensic(), c)
    return run(R, c), c


def test_an_answer_that_follows_the_other_definition_matches_it_and_not_the_default():
    found, _ = work(answer=1500, defs=TWO, known=KNOWN2, sql=SQL.replace("net", "gross"))
    assert {(v["definition"], v["matches"], v["is_default"], v["value"]) for v in found["definition_match"]} == {("net_revenue", False, True, 1000.0), ("gross_revenue", True, False, 1500.0)}
    assert found["dual_definition"] == [{"metric": "net_revenue", "definitions": 2}] and "check_conflict" not in found


def test_an_answer_that_follows_neither_matches_neither_and_two_equal_definitions_both_match():
    found, _ = work(answer=1300, defs=TWO, known=KNOWN2)
    assert [v["matches"] for v in found["definition_match"]] == [False, False]
    found, _ = work(answer=1000, check=800, defs=TWO, known=KNOWN2, figures={"net_amount": 1000.0, "gross_amount": 1001.0})
    assert [v["matches"] for v in found["definition_match"]] == [True, True]


def test_the_answer_is_held_against_the_definitions_only_when_it_is_not_the_checked_figure():
    found, c = work(defs=TWO, known=KNOWN2)
    assert "definition_match" not in found and "dual_definition" in found
    assert recomputes(c) == 1, "the default one is the checked figure; only the other is worked out"


@pytest.mark.parametrize("answer", [1000, 1500])
def test_where_there_are_two_definitions_each_is_written_down_with_its_figure(answer):
    found, _ = work(answer=answer, defs=TWO, known=KNOWN2)
    assert found["certified_definition"] == [
        {"definition": "net_revenue", "source": TABLE, "measure": "net_amount", "aggregate": "sum", "owner": "sales", "is_default": True, "value": 1000.0},
        {"definition": "gross_revenue", "source": TABLE, "measure": "gross_amount", "aggregate": "sum", "owner": "finance", "is_default": False, "value": 1500.0}]


def test_a_definition_that_gives_no_figure_is_still_written_down_and_free_text_is_not():
    odd = [TWO[0], replace(TWO[1], id="gross revenue", owner="ask finance, they know")]
    found, _ = work(defs=odd, known=KNOWN2, figures={"net_amount": 1000.0})
    assert found["certified_definition"][1] == {"definition": "gross_revenue", "source": TABLE, "measure": "gross_amount", "aggregate": "sum", "is_default": False}
    assert "certified_definition" not in work(known=KNOWN2)[0], "nobody could say which they are"


@pytest.mark.parametrize("path", [None, route(window=None), route(unknown=["filters"])])
def test_two_definitions_and_no_known_rows_is_said_and_not_guessed(path):
    found, c = work(answer=1500, defs=TWO, known=KNOWN2, path=path)
    assert found["could_not_check"] == [{"what": "route", "reason": "not_configured"}] and "definition_match" not in found


def test_one_definition_that_cannot_be_computed_leaves_no_half_comparison():
    found, _ = work(answer=1500, check=1000, defs=TWO, known=KNOWN2, figures={"net_amount": 1000.0})
    assert "definition_match" not in found and found["could_not_check"]


# ---- the SQL and the second route ---------------------------------------------------------------------------
def test_sql_that_follows_the_route_and_a_check_that_disagrees_is_a_conflict():
    found, _ = work(answer=700, check=1000)
    assert found["check_conflict"] == [{"between": "sql_matches_route", "gap": 0.3}]


@pytest.mark.parametrize("sql", [SQL.replace("net_amount", "gross_amount"), SQL.replace("'2026-03-01'", "'2026-02-01'"), SQL.replace("orders_certified", "orders_raw"), SQL + " AND o.region = 'west'", SQL.replace("SUM", "AVG"),
                                 None, "SELECT not sql at all (", SQL.replace("SUM(o.net_amount)", "my_udf(o.net_amount)")])
def test_sql_that_differs_or_cannot_be_read_explains_nothing_about_the_check(sql):
    found, _ = work(answer=700, check=1000, sql=sql)
    assert "check_conflict" not in found


@pytest.mark.parametrize("unknown", ["filters", "window", "measure"])
def test_a_route_that_is_not_known_in_every_part_cannot_show_that_the_sql_follows_it(unknown):
    found, _ = work(answer=700, check=1000, path=route(unknown=[unknown]))
    assert not any(v["between"] == "sql_matches_route" for v in found.get("check_conflict", []))


def test_two_routes_that_differ_are_a_conflict_whether_the_answer_follows_one_or_none():
    found, _ = work(answer=1000, check=1300, sql=None)
    assert found["check_conflict"] == [{"between": "second_route", "gap": round(300 / 1300, 4)}]
    found, _ = work(answer=640, check=1300, sql=None)
    assert found["check_conflict"][0]["between"] == "second_route"


def test_an_answer_that_agrees_with_the_check_by_a_wrong_route_puts_the_check_to_the_test():
    found, c = work(answer=1500, check=1500, sql=SQL.replace("net_amount", "gross_amount"))
    assert found["check_conflict"][0]["between"] == "second_route" and recomputes(c) == 1        # both went the same wrong way
    found, c = work(answer=1000, check=1000)
    assert found == {"skipped": [{"reason": "not_applicable"}], "_cost": 0.0} and recomputes(c) == 0         # nothing gives a reason to pay


EITHER = QuestionContext("revenue", ambiguous=True, has_definition_page=True, window="last_month", variants=[Variant("neighbor_metric", "net?"), Variant("neighbor_metric", "gross?")])
BOTH = {"net?": route(), "gross?": route(measure="gross_amount")}


@pytest.mark.parametrize("check, path, conflict", [(1000, BOTH, False), (1500, BOTH, False), (3000, BOTH, True), (1100, BOTH, True), (3000, {"net?": route()}, False), (3000, {}, False)])
def test_where_a_question_fits_two_metrics_the_check_has_to_be_the_figure_of_one(check, path, conflict):
    """Net is 1,000 and gross 1,500. Whichever was meant, a check of 3,000 is neither. Where one of the two is not known, it may be that one."""
    found, _ = work(answer=700, check=check, path=path, known=EITHER, sql=SQL.replace("2026-03-01", "2026-02-01"))
    assert [v["between"] for v in found.get("check_conflict", [])] == ["second_route"] * conflict


def test_a_statement_that_follows_one_of_two_readings_does_not_accuse_the_check():
    """The same board with a question that fits one metric only is a conflict, as above."""
    found, _ = work(answer=700, check=1000, known=EITHER)
    assert "check_conflict" not in found


def test_a_check_of_another_question_is_no_figure_to_hold_anything_against():
    found, _ = work(answer=640, path=None, check=1300, sql=None)
    assert set(found) == {"skipped", "_cost"}
    c = desk(check=Verified(1300.0, "sim", None, 0.1, period_start="2020-01-01", period_end="2020-02-01"))
    run(Verifier(), c)
    assert set(run(R, c)) == {"skipped", "_cost"}


# ---- arithmetic an admin declared ---------------------------------------------------------------------------------
def told(rules, **views):
    known = {m: {"view": TABLE, "measure": m} for m in ("new_business", "renewals", "refunds", "denied", "claims", "balance", "paid_in", "paid_out")} | views
    return {"verify": {"metric_identities": {"net_revenue": rules}}, "endpoints": {"verifier_metric_views": known}}


PARTS = {"net_amount": 1000.0, "new_business": 600.0, "renewals": 400.0, "refunds": 50.0, "denied": 10.0, "claims": 100.0, "balance": 900.0, "paid_in": 200.0, "paid_out": 100.0}


@pytest.mark.parametrize("answer, check, claim, side, conflict", [(1000, 1000, "reconciles", None, False), (700, 1000, "does_not_reconcile", "answer", False),
                                                                  (1000, 700, "does_not_reconcile", "verified", True), (700, 700, "does_not_reconcile", "unknown", True), (700, 1500, "does_not_reconcile", "unknown", True)])
def test_both_figures_are_held_against_the_parts(answer, check, claim, side, conflict):
    found, _ = work(answer=answer, check=check, sql=None, config=told(["new_business", "renewals"]), figures=PARTS)
    v = found[claim][0]
    assert v["identity"] == "sum_of_parts" and v.get("side") == side
    assert any(x["between"] == "reconciliation" for x in found.get("check_conflict", [])) is conflict


@pytest.mark.parametrize("rules, identity", [
    ([{"identity": "sum_of_parts", "parts": ["new_business", "renewals"]}], "sum_of_parts"),
    ([{"identity": "sum_of_parts", "parts": ["new_business", "renewals", {"metric": "refunds", "sign": -1}, {"metric": "refunds"}]}], "sum_of_parts"),
    ([{"identity": "sum_of_parts", "by": "region", "values": ["west", "east"]}], "sum_of_parts"),
    ([{"identity": "sub_periods"}], "sub_periods"),
    ([{"identity": "numerator_over_denominator", "over": ["denied", "claims"], "scale": 10000}], "numerator_over_denominator"),
    ([{"identity": "roll_forward", "opening": "balance", "changes": ["paid_in", {"metric": "paid_out", "sign": -1}]}], "roll_forward")])
def test_each_kind_of_rule_can_be_declared_and_holds_or_breaks(rules, identity):
    whole = Interval(date(2026, 3, 1), date(2026, 4, 1))

    def figures(spec):
        v = PARTS.get(spec.measure)
        if spec.filters:
            return {"west": 700.0, "east": 300.0}[spec.filters["region"]]
        if spec.measure == "net_amount" and spec.window != whole:
            return v * (spec.window.end - spec.window.start).days / 31
        if spec.measure == "balance":
            assert spec.window == Interval(date(2026, 2, 28), date(2026, 3, 1))      # the day before the period begins
        return v
    found, _ = work(sql=None, config=told(rules), figures=figures)
    assert found["reconciles"][0]["identity"] == identity, found
    found, _ = work(answer=800, sql=None, config=told(rules), figures=figures)
    assert found["does_not_reconcile"][0] == {"identity": identity, "side": "answer", "gap": 0.2}


@pytest.mark.parametrize("aggregate", ["count_distinct", "avg", "rate", "min", "max"])
def test_parts_of_a_distinct_count_an_average_or_a_rate_are_never_added_up(aggregate):
    assert aggregate not in ADDS_UP
    for rule in ({"identity": "sub_periods"}, {"identity": "sum_of_parts", "by": "region", "values": ["west", "east"]}, "new_business"):
        found, _ = work(sql=None, config=told([rule, rule]), path=route(aggregate=aggregate), figures=lambda s: 1000.0)
        assert "reconciles" not in found and "does_not_reconcile" not in found


@pytest.mark.parametrize("rule", [{"identity": "sub_periods"}, {"identity": "sum_of_parts", "by": "region", "values": ["west", "east"]}])
def test_a_metric_view_is_cut_into_parts_only_when_the_admin_says_it_adds_up(rule):
    """1,000 customers in the month and 600 in each part of it: they come back. The view does not say that it counts people."""
    figures = lambda s: 1000.0 if not s.filters and (s.window.end - s.window.start).days == 31 else 600.0  # noqa: E731
    found, _ = work(sql=None, config=told([rule]), path=route(aggregate="measure"), figures=figures)
    assert not {"does_not_reconcile", "check_conflict", "reconciles"} & set(found)
    for said, tried in ((True, True), ("yes", False), (False, False)):
        found, _ = work(sql=None, config=told([{**rule, "adds_up": said}]), path=route(aggregate="measure"), figures=figures)
        assert ("does_not_reconcile" in found) is tried
    found, _ = work(sql=None, config=told([{**rule, "adds_up": True}]), path=route(aggregate="count_distinct"), figures=figures)       # known to be a distinct count: no word changes that
    assert "does_not_reconcile" not in found
    found, _ = work(sql=None, config=told(["new_business", "renewals"]), path=route(aggregate="measure"), figures=PARTS)              # metrics named one by one are the admin's word already
    assert found["reconciles"]


@pytest.mark.parametrize("change", ["filter", "source", "join", "none"])
def test_sql_follows_the_route_only_when_every_part_was_compared(change):
    """The parts as Forensic posts them: one left out, or one nobody could tell, is no proof."""
    parts = [{"part": p, "outcome": "same"} for p in ("source", "measure", "aggregate", "window", "filter", "join", "rows") if p != change or change == "join"]
    parts = [{**p, "outcome": "cannot_tell"} if p["part"] == change == "join" else p for p in parts] + [{"part": "grain", "outcome": "cannot_tell"}]
    c = desk("Net revenue last month was $700.", path=route(), check=Verified(1000.0, "sim", None, 0.1), figures={"net_amount": 1000.0},
             findings=[("forensic", "sql_diff", {"kind": "none", "quality": "exact"}), *(("forensic", "sql_part", p) for p in parts)])
    run(Verifier(), c)
    assert ("check_conflict" in run(R, c)) is (change == "none")


@pytest.mark.parametrize("rules", [None, "new_business", [], ["nobody_knows", "renewals"], [{"identity": "made_up"}], [{"identity": "sum_of_parts", "by": "region; DROP", "values": ["a", "b"]}], [{"identity": "roll_forward"}],
                                   [{"identity": "numerator_over_denominator", "over": ["denied"]}], [{"identity": "sum_of_parts", "parts": ["new_business"]}], [7, 8]])
def test_a_rule_that_cannot_be_read_declares_nothing(rules):
    found, _ = work(sql=None, config=told(rules), figures=PARTS)
    assert not {"reconciles", "does_not_reconcile", "check_conflict"} & set(found)


def test_a_route_that_gives_no_number_gives_no_conflict():
    for bad in (float("nan"), float("inf"), None):
        found, _ = work(answer=1000, check=1300, sql=None, figures={"net_amount": bad})
        assert "check_conflict" not in found, bad


def test_a_sum_with_a_part_missing_says_nothing():
    found, _ = work(sql=None, config=told(["new_business", "renewals"]), figures={"net_amount": 1000.0, "new_business": 600.0})
    assert "reconciles" not in found and "does_not_reconcile" not in found


def test_the_budget_is_never_passed_and_no_test_is_begun_that_cannot_be_finished():
    many = [{"identity": "sum_of_parts", "by": "region", "values": [str(k) for k in range(9)]}]
    for price in (0.02, 0.1, 0.3, 0.9):
        found, c = work(answer=700, sql=None, config={**told(many), "budget": {"cost_per_recompute": price}}, figures=lambda s: 1000.0 if not s.filters else 111.0, price=price, defs=TWO, known=KNOWN2)
        paid = run(R, c)["_cost"]          # the charter is held by `run`
        assert found["_cost"] <= 0.8 and paid <= 0.8, price
    assert "does_not_reconcile" in work(answer=700, sql=None, config=told(many), figures=lambda s: 1000.0 if not s.filters else 1000 / 9)[0]


def test_a_sum_that_cannot_be_afforded_whole_is_not_begun():
    parts = [{"identity": "sum_of_parts", "by": "region", "values": [str(k) for k in range(9)]}]
    for price, asked in ((0.05, 9), (0.1, 0)):
        _, c = work(sql=None, config={**told(parts), "budget": {"cost_per_recompute": price}}, price=price, figures=lambda s: 1000.0 if not s.filters else 1000 / 9)
        assert sum(n == "recompute" and bool(spec.filters) for n, spec in c.platform.calls) == asked, price


def test_the_pieces_of_a_period_cover_it_once():
    """1,640 periods: every ninth day of 2024 crossed with lengths from two days to two years."""
    for k in range(0, 366, 9):
        for days in (2, 3, 7, 8, 9, 15, 28, 29, 30, 31, 32, 45, 59, 60, 61, 90, 91, 92, 120, 181, 182, 183, 184, 200, 250, 300, 330, 350, 364, 365, 366, 367, 400, 450, 500, 550, 600, 650, 700, 731):
            w = Interval(date(2024, 1, 1) + timedelta(days=k), date(2024, 1, 1) + timedelta(days=k + days))
            p = _pieces(w)
            assert p[0].start == w.start and p[-1].end == w.end and all(a.end == b.start for a, b in zip(p, p[1:])) and all(x.start < x.end for x in p) and 2 <= len(p) <= 7, (w, p)


@pytest.mark.parametrize("where", ["definitions", "recompute"])
def test_an_outage_is_passed_on(where):
    c = desk("Net revenue last month was $1,500.", path=route(), defs=TWO, known=KNOWN2, check=Verified(1000.0, "metric_view", None, 0.1), figures={"net_amount": 1000.0, "gross_amount": 1500.0})
    run(Verifier(), c)
    c.platform.gone = (where,)
    with pytest.raises(Unavailable):
        R.execute(c)
