"""Did a fix help, which table fell, and what earlier rulings say: each decision tried on both sides of its limit."""
import math
import random
from datetime import timedelta

import pytest

from core import effect, ledger, stats, util
from core.log import setting
from rules import engine, precedents
from tests.behaviour.desk import START, WHO, Board
from tests.behaviour.test_learned import ruled


# ---- one answer --------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("basis, failed", [(None, None), ([], None), (["follow_up"], None), (["thumb_up"], False), (["thumb_down"], True), (["thumb_up", "rephrase"], False), (["thumb_down", "share"], True), (["share"], False), (["schedule"], False), (["artifact"], False), (["notification"], False), (["share", "rephrase"], True), (["error"], True), (["cancel"], True), (["abandon"], True), (["stated_expectation"], True)])
def test_did_an_answer_fail(basis, failed):
    assert effect.outcome(basis) is failed


def test_one_voice_counts_once_with_its_last_word():
    assert effect.last_word([("a", True), ("b", None), ("a", False), ("c", True), ("a", None)]) == [False, True] and effect.tally([True, None, False, True]) == (2, 3) and effect.tally([]) == (0, 0)


# ---- a fix in use --------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("pairs, kw, verdict", [([(30, 40), (4, 40)], {}, "helped"), ([(4, 40), (30, 40)], {}, "harmed"), ([(20, 40), (20, 40)], {}, "inconclusive"), ([(3, 4), (0, 4)], {}, "inconclusive"), ([(0, 0), (5, 5)], {}, "inconclusive"), ([(5, 5), (0, 0)], {}, "inconclusive"),
                                                ([(30, 40), (4, 40), (20, 40), (20, 40)], {}, "helped"), ([(300, 400), (40, 400), (300, 400), (40, 400)], {}, "inconclusive"), ([(300, 400), (40, 400), (0, 0), (20, 40)], {}, "inconclusive"), ([(300, 400), (40, 400), (20, 40), (0, 0)], {}, "inconclusive"),
                                                ([(160, 4000), (40, 4000)], {}, "helped"), ([(160, 4000), (110, 4000)], {}, "inconclusive"), ([(160, 4000), (110, 4000)], {"min_effect": 0.01}, "helped"), ([(1600, 4000), (1960, 4000)], {}, "inconclusive"), ([(1600, 4000), (1960, 4000)], {"min_effect": 0.05}, "harmed"),
                                                ([(100, 1000), (200, 1000), (400, 1000), (800, 1000)], {}, "inconclusive"), ([(100, 1000), (400, 1000), (400, 1000), (420, 1000)], {}, "harmed")])
def test_whether_a_fix_helped(pairs, kw, verdict):
    out = effect.fix_effect(*pairs, **kw)
    assert out["verdict"] == verdict and out["controlled"] is (len(pairs) == 4) and -1 <= out["low"] <= out["change"] <= out["high"] <= 1


def test_the_numbers_behind_it():
    rng = random.Random(5)
    for _ in range(60):
        b, a, cb, ca = ((k, n) for n in [rng.randrange(1, 80) for _ in range(4)] for k in [rng.randrange(n + 1)])
        rate, ends = lambda p: p[0] / p[1], lambda p: stats.binom_interval(*p)  # noqa: E731
        up, down = lambda p: ends(p)[1] - rate(p), lambda p: rate(p) - ends(p)[0]  # noqa: E731
        change, low, high = effect._points(b, a, cb, ca, 0.05)
        assert change == pytest.approx(rate(a) - rate(b) - rate(ca) + rate(cb)) and low == pytest.approx(max(-1, change - math.sqrt(down(a)**2 + up(b)**2 + up(ca)**2 + down(cb)**2))) and high == pytest.approx(min(1, change + math.sqrt(up(a)**2 + down(b)**2 + down(ca)**2 + up(cb)**2)))
        plain = effect.fix_effect(b, a)
        assert (plain["low"], plain["high"]) == tuple(round(x, 4) for x in stats.difference(b, a)) and plain["change"] == round(rate(a) - rate(b), 4) and plain["useful"] == round(min(0.1, min(rate(b), rate(b)) / 2), 4) and plain["no_use"] is (stats.difference(b, a)[0] > -min(0.1, rate(b) / 2))
        smooth = lambda p: (p[0] + 0.5) / (p[1] + 1)  # noqa: E731
        would = smooth(b) * smooth(ca) / smooth(cb)
        change, low, high = effect._proportion(b, a, cb, ca, 0.05)
        assert change == pytest.approx(rate(a) - min(1, would)) and low <= change <= high
        both = effect.fix_effect(b, a, cb, ca)
        points, share = effect._points(b, a, cb, ca, 0.05), (change, low, high)
        assert (both["low"], both["high"]) == (round(min(points[1], low), 4), round(max(points[2], high), 4)) and both["change"] == (round(min(points[0], share[0], key=abs), 4) if (points[0] > 0) == (share[0] > 0) else 0)
    assert effect.fix_effect((1, 2), (1, 2), (1, 2), None)["controlled"] is False


def test_a_shared_movement_by_proportion():
    """Everything doubles: with many answers the range closes in on no effect at all."""
    change, low, high = effect._proportion((20_000, 100_000), (40_000, 100_000), (10_000, 100_000), (20_000, 100_000), 0.05)
    assert abs(change) < 1e-3 and -0.02 < low < 0 < high < 0.02
    rate = 0.2
    sd = lambda k, n: stats.binom_interval(k, n)  # noqa: E731
    logs = [(20_000, 1), (20_000, 1), (10_000, -1)]
    down = sum((math.log((k / 1e5) / sd(k, 100_000)[0]) if s > 0 else math.log(sd(k, 100_000)[1] / (k / 1e5))) ** 2 for k, s in logs)
    most_low = 2 * rate * (1 - math.exp(-math.sqrt(down)))
    assert high == pytest.approx(change + math.hypot(sd(40_000, 100_000)[1] - 0.4, most_low), rel=0.01)


# ---- a proof by asking again -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("runs, look, kw, verdict", [([((0, 5), (5, 5))], 0, {}, "passed"), ([((0, 5), (0, 5))], 0, {}, "unclear"), ([((0, 30), (1, 30))], 0, {}, "failed"), ([((2, 5), (4, 5))], 0, {}, "unclear"), ([], 0, {}, "unclear"), ([((0, 0), (5, 5))], 0, {}, "unclear"), ([((5, 5), (0, 0))], 0, {}, "unclear"), ([((0, 3), (3, 3)), ((0, 3), (3, 3))], 0, {}, "passed"),
                                                     ([((100, 1000), (190, 1000))], 0, {}, "failed"), ([((100, 1000), (190, 1000))], 0, {"min_effect": 0.05}, "passed"), ([((1, 6), (5, 6))], 0, {}, "unclear"), ([((0, 4), (3, 4))], 0, {}, "unclear")])
def test_a_proof(runs, look, kw, verdict):
    out = effect.proof_verdict(runs, look, **kw)
    assert out["verdict"] == verdict
    if runs and all(x[1] for r in runs for x in r):
        kb, nb, ka, na = (sum(r[i][j] for r in runs) for i in (0, 1) for j in (0, 1))
        assert out["gain"] == round(ka / na - kb / nb, 3) and out["p_value"] == round(stats.rose_together(runs), 5) and (out["low"], out["high"]) == tuple(round(x, 3) for x in stats.difference((kb, nb), (ka, na)))


def test_a_later_look_asks_for_a_little_more():
    between = next([((k, n), (j, n))] for n in range(5, 30) for k in range(n) for j in range(k, n + 1) if 0.0151 < stats.rose((k, n), (j, n)) < 0.0199 and (j - k) / n > 0.1)
    assert [effect.proof_verdict(between, look)["verdict"] for look in (0, 1, 2, 9)] == ["passed", "unclear", "unclear", "unclear"]


def test_how_many_more_runs():
    assert effect.more_runs([]) is None and effect.more_runs([((0, 0), (1, 1))]) is None and effect.more_runs([((5, 10), (5, 10))]) is None and effect.more_runs([((0, 11), (1, 11))]) is None
    for runs in ([((2, 5), (4, 5))], [((0, 2), (1, 2)), ((1, 3), (3, 3))], [((6, 20), (9, 20))]):
        n, times = sum(x[1] for r in runs for x in r), 2
        while stats.rose_together([tuple((k * times, m * times) for k, m in r) for r in runs]) > 0.015:
            times += 1
        assert effect.more_runs(runs) == ((times - 1) * n if times <= 20 else None) and effect.more_runs(runs, most=times) == (times - 1) * n and effect.more_runs(runs, most=times - 1) is None


@pytest.mark.parametrize("first, before, after, told", [((0, 1), (12, 12), (5, 12), "worse"), ((2, 3), (3, 3), (3, 3), "unclear"), ((9, 10), (3, 3), (9, 10), "same"), ((2, 3), (4, 4), (3, 3), "same"), ((2, 3), (4, 4), (2, 3), "unclear"), ((1, 1), (2, 4), (4, 4), "same")])
def test_whether_a_question_got_worse(first, before, after, told):
    assert effect.harm(first, before, after) == told


def test_many_small_losses():
    assert not effect.harm_together([((5, 5), (3, 5))]) and effect.harm_together([((5, 5), (3, 5))] * 6) and not effect.harm_together([((3, 5), (5, 5))] * 6)


@pytest.mark.parametrize("first, before, after", [((2, 3), (3, 3), (3, 3)), ((0, 1), (5, 8), (4, 7)), ((1, 2), (10, 10), (2, 8))])
def test_how_much_likelier_no_change_is(first, before, after):
    kb, nb, ka, na = *before, first[0] + after[0], first[1] + after[1]
    like = lambda q, p: (q**kb * (1 - q) ** (nb - kb)) * (p**ka * (1 - p) ** (na - ka))  # noqa: E731
    grid = [k / 4000 for k in range(1, 4001)]
    assert effect.halved(first, before, after) == pytest.approx(max(like(q, q) for q in grid) / max(like(q, q / 2) for q in grid), rel=1e-3)


# ---- precedents ---------------------------------------------------------------------------------------------------------------------
def settled(b, n=0, **kw):
    return b.add("precedents", **{"pattern_key": "revenue", "state": "active", "scope": "pattern", "binding": False, "verdict": "ai_wrong", "sub_cause": "wrong_source", "cases": ["c0"], "case_count": 1, "decided_at": util.iso(START + timedelta(minutes=n)), "last_seen": util.iso(), **kw})


def ruling(b, n=0, **kw):
    return settled(b, n, **{"scope": "metric", "pattern_key": None, "metric": "net_revenue", "binding": True, "verdict": "org_disagrees", "sub_cause": None, **kw})


def test_earlier_cases_binding_ones_first(monkeypatch):
    b = Board()
    case = b.case(metric="net_revenue")
    late, early, bound = settled(b, 5), settled(b, 1), settled(b, 9, binding=True)
    settled(b, 0, state="superseded"), settled(b, 0, pattern_key="other"), (rule := ruling(b, pattern_key="revenue"))
    ids = lambda c: [p["precedent_id"] for p in precedents.for_case(b.store, c)]  # noqa: E731
    want = [bound["precedent_id"], early["precedent_id"], late["precedent_id"]]
    assert ids(case) == want and ids({**case, "pattern_key": None}) == []
    b.add("findings", case_id=case["case_id"], claim="x", value={})
    for verdict, more in (("org_disagrees", [rule["precedent_id"]]), ("data_wrong", [])):
        monkeypatch.setattr(engine, "decide", lambda *a, v=verdict, **k: {"verdict": v})
        assert ids(case) == want + more
    monkeypatch.setattr(engine, "decide", lambda *a, **k: {"verdict": "org_disagrees"})
    assert ids(b.case(metric="net_revenue", pattern_key="zz")) == [], "no evidence, no dispute"


def test_which_ruling_on_a_metric_is_in_force():
    b = Board()
    at = lambda m: util.iso(START + timedelta(minutes=m))  # noqa: E731
    general, own, limited = ruling(b, 9, domain=None), ruling(b, 1, domain="finance"), ruling(b, 3, domain="finance", effective_from=at(10), expires_at=at(20))
    ruling(b, 99, domain="sales"), ruling(b, 99, state="proposed"), ruling(b, 99, metric="other"), settled(b, 99, metric="net_revenue")
    now = lambda m, domain="finance": (precedents.in_force(b.store, "net_revenue", domain, at(m)) or {}).get("precedent_id")  # noqa: E731
    assert [now(m) for m in (9, 10, 19, 20)] == [own["precedent_id"], limited["precedent_id"], limited["precedent_id"], own["precedent_id"]] and now(15, "hr") == general["precedent_id"] and precedents.in_force(b.store, None, "finance") is None and precedents.in_force(b.store, "zz", "finance") is None and precedents.in_force(b.store, "net_revenue", "finance")["precedent_id"] == own["precedent_id"]


def test_a_settled_case_becomes_or_strengthens_a_precedent():
    b = Board()
    one, two, other = ruled(b), ruled(b), ruled(b, "data_wrong", None)
    v = lambda c: {"verdict": c.get("v", "ai_wrong"), "sub_cause": "wrong_source"}  # noqa: E731
    for c in (one, two, other):
        b.store.update("cases", {"case_id": c["case_id"]}, {"pattern_key": "revenue"})
    one, two, other = (b.get(c, "cases") for c in (one, two, other))
    pid = precedents.record(b.store, one, v(one), "Read the gold table.")
    p = b.store.get("precedents", pid)
    assert (p["state"], p["binding"], p["cases"], p["case_count"], p["scope"], p["supersedes"], p["decision"], p["decided_at"], p["domain"]) == ("active", False, [one["case_id"]], 1, "pattern", None, "Read the gold table.", util.iso(), one["domain"]) and b.log("precedent.recorded")[0]["detail"] == {"case_id": one["case_id"], "binding": False}
    b.later()
    assert precedents.record(b.store, two, v(two), "") == pid == precedents.record(b.store, two, v(two), "")
    p = b.store.get("precedents", pid)
    assert (p["cases"], p["case_count"], p["decision"], p["binding"], p["last_seen"]) == (sorted([one["case_id"], two["case_id"]]), 2, "Read the gold table.", False, util.iso())
    assert precedents.record(b.store, two, v(two), "New words.", binding=True) == pid and b.store.get("precedents", pid)["binding"] and b.store.get("precedents", pid)["decision"] == "New words."
    new = precedents.record(b.store, other, {"verdict": "data_wrong", "sub_cause": None}, "It was stale.")
    assert b.store.get("precedents", pid)["state"] == "superseded" and b.store.get("precedents", new)["supersedes"] == pid and b.store.count("precedents", {"state": "active"}) == 1
    again = precedents.record(b.store, {**one, "pattern_key": "revenue"}, {"verdict": "data_wrong", "sub_cause": "x"}, "", binding=True)
    assert again != new, "another cause is another ruling"


def test_a_case_that_settled_nothing_is_no_precedent():
    b = Board()
    c = ruled(b, outcome="overturned")
    assert precedents.record(b.store, c, {"verdict": "unresolved"}, "d") is None and b.store.count("precedents") == 0 and precedents.record(b.store, c, {"verdict": "ai_wrong"}, "d", binding=True)


def test_a_precedent_loses_the_case_that_says_something_else_now():
    b = Board()
    rows = [settled(b, cases=["c1", "c2"], case_count=2), settled(b, cases=["c1"]), settled(b, cases=["c1"], binding=True), settled(b, cases=["c9"]), settled(b, cases=["c1"], verdict="data_wrong", sub_cause=None), settled(b, cases=None)]
    assert precedents.withdraw(b.store, "c1", "data_wrong", None) == 2
    now = [b.get(r, "precedents") for r in rows]
    assert [(r["state"], r["cases"]) for r in now] == [("active", ["c2"]), ("withdrawn", []), ("active", ["c1"]), ("active", ["c9"]), ("active", ["c1"]), ("active", None)] and now[0]["case_count"] == 1 and [a["subject"] for a in b.log("precedent.withdrawn")] == [rows[1]["precedent_id"]]
    assert precedents.withdraw(b.store, "c1", None, None) == 1


def test_a_ruling_waits_for_an_admin_and_replaces_the_one_before():
    b = Board()
    b.case(metric="net_revenue"), b.case(metric="net_revenue", domain="hr"), b.case(metric="net_revenue", planted=True)
    at = lambda d: util.iso(START + timedelta(days=d))  # noqa: E731
    rule = lambda **kw: precedents.record_ruling(b.store, "net_revenue", kw.pop("domain", "finance"), "The gold table.", WHO, "asked twice", **kw)  # noqa: E731
    for bad in ({"expires_at": at(0)}, {"effective_from": at(3), "expires_at": at(2)}):
        with pytest.raises(ValueError, match="end after"):
            rule(**bad)
    first = rule()
    p, = b.store.select("proposals")
    assert (p["kind"], p["target"], p["state"], p["change"]["precedent_id"], p["replay"]) == ("metric_ruling", "net_revenue in finance", "proposed", first, {"cases": 1}) and b.store.get("precedents", first)["state"] == "proposed" and b.store.get("precedents", first)["effective_from"] == util.iso() and precedents.in_force(b.store, "net_revenue", "finance") is None
    with pytest.raises(ValueError, match="already waiting"):
        rule()
    assert rule(domain=None) and precedents.disputes(b.store, None) == [] and len(precedents.disputes(b.store, "net_revenue")) == 2
    precedents.put_in_force(b.store, first, WHO), b.store.update("proposals", {"state": "proposed"}, {"state": "approved"})
    assert b.store.get("precedents", first)["state"] == "active"
    second = rule(effective_from=at(5))
    precedents.put_in_force(b.store, second, WHO), b.store.update("proposals", {"state": "proposed"}, {"state": "approved"})
    assert (b.store.get("precedents", first)["state"], b.store.get("precedents", first)["expires_at"], b.store.get("precedents", second)["supersedes"]) == ("active", at(5), first)
    third = rule(effective_from=at(6), expires_at=at(7))
    precedents.put_in_force(b.store, third, WHO), b.store.update("proposals", {"state": "proposed"}, {"state": "approved"})
    assert b.store.get("precedents", second)["expires_at"] is None and b.store.get("precedents", third)["supersedes"] is None
    util.set_now(START + timedelta(days=6))
    fourth = rule()
    precedents.put_in_force(b.store, fourth, WHO)
    assert {b.store.get("precedents", x)["state"] for x in (first, second, third)} == {"superseded"} and len(b.log("precedent.in_force")) == 4
    ended = ruling(b, state="proposed", expires_at=util.iso())
    with pytest.raises(ValueError, match="already ended"):
        precedents.put_in_force(b.store, ended["precedent_id"], WHO)
    precedents.refuse(b.store, ended["precedent_id"], WHO), precedents.refuse(b.store, fourth, WHO)
    assert b.get(ended, "precedents")["state"] == "rejected" and b.store.get("precedents", fourth)["state"] == "active" and len(b.log("precedent.refused")) == 2


def test_what_is_retired():
    b = Board()
    old = lambda d: util.iso(START - timedelta(days=d))  # noqa: E731
    rows = [settled(b, last_seen=old(121)), settled(b, last_seen=old(120)), settled(b, last_seen=old(999), binding=True), ruling(b, expires_at=util.iso()), ruling(b, expires_at=old(-1)), settled(b, last_seen=None), settled(b, expires_at=old(1))]
    assert precedents.retire_stale(b.store) == 3 and [b.get(r, "precedents")["state"] for r in rows] == ["retired", "active", "active", "expired", "active", "retired", "active"] and len(b.log("precedent.retired")) == 3 and precedents.retire_stale(b.store, 120) == 0


# ---- the ledger --------------------------------------------------------------------------------------------------------------------------
def answers(n, failed, late, assets=("t",), domain="sales", start=0):
    return [{"time": "2" if late else "1", "domain": domain, "voice": (f"{domain}{assets}{late}{start + i}", "k"), "assets": sorted(assets), "satisfaction": 0.0 if i < failed else 1.0, "failed": i < failed} for i in range(n)]


def test_an_area_falls_when_more_of_its_answers_fail():
    fall = lambda *parts, **kw: [(f["kind"], f["asset"], f["with"]) for f in ledger.falls([r for p in parts for r in p], "2", **kw)]  # noqa: E731
    assert fall(answers(40, 4, False), answers(40, 20, True)) == [("area", "sales", [])] and fall(answers(40, 20, False), answers(40, 4, True)) == [] and fall(answers(40, 4, False), answers(40, 6, True)) == []
    assert fall(answers(400, 40, False), answers(400, 96, True)) == [] and fall(answers(400, 40, False), answers(400, 96, True), least=0.13) == [("area", "sales", [])] and fall(answers(400, 100, False), answers(400, 200, True), least=0.25) == [("area", "sales", [])]
    assert fall(answers(5, 0, False), answers(5, 5, True)) == [("area", "sales", [])] and fall(answers(4, 0, False), answers(40, 40, True)) == [] and fall(answers(40, 0, False), answers(4, 4, True)) == []
    f, = ledger.falls(answers(40, 4, False) + answers(40, 20, True), "2")
    assert f["rise"] == pytest.approx(0.4) and f["volume"] == 40 and f["p"] == pytest.approx(stats.rose((4, 40), (20, 40))) and set(f) == {"kind", "asset", "domain", "p", "rise", "volume", "with"}
    one_person = [{**r, "voice": ("ann", "k")} for r in answers(40, 20, True)]
    assert fall(answers(40, 4, False), one_person) == []


def test_a_table_is_blamed_only_for_what_its_area_does_not_explain():
    calm = answers(60, 6, False, ("a",)) + answers(60, 6, True, ("a",))
    names = lambda rows: [(f["kind"], f["asset"], f["with"]) for f in ledger.falls(rows, "2")]  # noqa: E731
    bad = answers(60, 6, False, ("b",)) + answers(60, 42, True, ("b",))
    assert ("table", "b", []) in names(calm + bad) and ("table", "a", []) not in names(calm + bad)
    both = answers(60, 6, False, ("a",)) + answers(60, 42, True, ("a",)) + bad
    assert names(both) == [("area", "sales", [])], "the whole area fell"
    f = next(x for x in ledger.falls(calm + bad, "2") if x["kind"] == "table")
    assert f["rise"] == pytest.approx(0.6) and f["volume"] == 60
    together = answers(60, 6, False, ("b", "c")) + answers(60, 42, True, ("b", "c")) + calm
    named = [f for f in ledger.falls(together, "2") if f["kind"] == "table"]
    assert [(f["asset"], f["with"]) for f in named] == [("b", ["c"])], "always used together: one is named and the other stands beside it"
    apart = bad + answers(60, 6, False, ("d",)) + answers(60, 42, True, ("d",)) + [r for k in range(4) for r in answers(60, 6, False, ("a",), start=100 * k) + answers(60, 6, True, ("a",), start=100 * k)]
    assert sorted(f["asset"] for f in ledger.falls(apart, "2") if f["kind"] == "table") == ["b", "d"]


def test_how_far_an_asset_is_trusted():
    row = lambda sat, *assets, domain="sales", failed=None: {"satisfaction": sat, "assets": list(assets), "domain": domain, "failed": failed}  # noqa: E731
    out = ledger._trust([row(1.0, "a", failed=False), row(0.5, "a", "b", failed=True), row(0.0, "c", domain="hr"), row(1.0)])
    mean, sales, hr = 0.5, (1.5 + 0.5 * 4) / 6, (0 + 0.5 * 4) / 5
    assert out["a"]["trust"] == round((1.25 + sales * 4) / 5.5, 3) and out["b"]["trust"] == round((0.25 + sales * 4) / 4.5, 3) and out["c"] == {"trust": round(hr * 4 / 5, 3), "low": 0.0, "high": 1.0, "volume": 1, "domain": "hr"} and mean == 0.5
    assert (out["a"]["low"], out["a"]["high"]) == tuple(round(x, 3) for x in stats.binom_interval((1.25 + sales * 4) / 5.5 * 2, 2, 0.1)) and ledger._trust([]) == {}


def test_the_ledger_of_a_fortnight():
    b = Board()
    util.set_now(START + timedelta(days=28))
    k = iter(range(10_000))

    def say(day, n, failed, assets=("s.a",), **kw):
        for i in range(n):
            t = b.add("turns_redacted", **{"time": util.iso(START + timedelta(days=day)), "cited_assets": list(assets), "agent": None, "domain": "sales", "person_hash": f"p{next(k)}", "pattern_key": "x", "status": "ok", **kw})
            b.add("scores", turn_id=t["turn_id"], scored_at=t["time"], satisfaction=0.0 if i < failed else 1.0, basis=["thumb_down" if i < failed else "thumb_up"])
    say(3, 40, 4), say(13.9, 1, 0), say(14, 40, 30), say(20, 2, 0, ("s.b",), agent="agent:x"), say(27, 1, 0, ("s.c",), domain=None), say(-1, 5, 5, ("s.old",))
    b.add("turns_redacted", time=util.iso(START + timedelta(days=20)), cited_assets=["s.none"], domain="sales")

    class P:
        seen = None

        def changes(self, since):
            self.seen = since
            return [{"asset": "sales", "change_type": "old", "time": util.iso(START)}, {"asset": "sales", "change_type": "schema_change", "time": util.iso(START + timedelta(days=13))}]
    p = P()
    out = ledger.compute(b.store, b.cfg, p)
    rows = {r["asset"]: r for r in b.store.select("asset_trust")}
    assert p.seen == util.iso(START) and out["assets"] == 4 and out["period"] == "2026-11-30" and set(rows) == {"s.a", "s.b", "s.c", "agent:x"} and rows["agent:x"]["asset_type"] == "agent" and rows["s.a"]["asset_type"] == "table" and rows["s.c"]["domain"] == "unknown" and rows["s.a"]["volume"] == 40 and rows["s.a"]["trend"] < -0.4 and rows["s.b"]["trend"] == 0
    a, = out["alerts"]
    assert (a["kind"], a["asset"], a["volume"], a["change"]) == ("area", "sales", 42, {"type": "schema_change", "time": util.iso(START + timedelta(days=13))}) and a["message"] == "Answers about sales fail more often than in the period before, by 62 points, after a schema_change." and a["trend"] == -0.617 and setting(b.store, "ledger.alerts")[0]["asset"] == "sales" and len(b.alerts("trust_drop")) == 1
    ledger.compute(b.store, b.cfg, p)
    assert len(b.alerts("trust_drop")) == 1 and b.store.count("asset_trust") == 4 and b.log("ledger.computed")[0]["detail"] == {"assets": 4, "alerts": 1}
    assert ledger.compute(b.store, b.cfg)["alerts"][0]["change"] is None


def test_where_demand_meets_low_trust():
    b = Board()
    ask = lambda domain, person, sat=None, day=1, **kw: (lambda t: sat is None or b.add("scores", turn_id=t["turn_id"], satisfaction=sat, scored_at=t["time"]))(b.add("turns_redacted", **{"time": util.ago(days=day), "domain": domain, "person_hash": person, "status": "ok", "cited_assets": ["s.t"], **kw}))  # noqa: E731
    for k in range(5):
        ask("sales", f"p{k}", 1.0 if k < 3 else 0.0)
    ask("sales", "p1", status="error"), ask("sales", "p1", cited_assets=[]), ask("sales", "p9", day=31)
    for k in range(4):
        ask("hr", f"q{k}", 1.0), ask("hr", f"q{k}", 1.0)
    for k in range(5):
        ask("ops", f"q{k}"), ask("ops", f"q{k}")
    b.case("act", domain="sales"), b.case("review", domain="sales"), b.case("close", domain="sales"), b.case("learn", domain="sales")
    ops, sales = ledger.demand_map(b.store, b.cfg)
    half = 1.64 * math.sqrt(0.24 / 5)
    assert sales == {"domain": "sales", "demand": 7, "trust": 0.6, "low": round(0.6 - half, 3), "high": round(0.6 + half, 3), "unanswered": 2, "people": 5, "open_cases": 2} and (ops["demand"], ops["trust"], ops["open_cases"], ops["low"]) == (10, 0, 0, 0)
    assert len(ledger.demand_map(b.store, b.cfg, days=32)) == 2 and ledger.demand_map(b.store, b.cfg, days=32)[1]["people"] == 6
