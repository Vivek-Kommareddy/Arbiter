"""Falls in the ledger and the random second looks, against worlds where the truth is known (criterion 10)."""
import random
from collections import Counter

import pytest

from agents.auditor import agent as auditor
from core import learning, ledger, stats, util
from core.log import setting
from tests.decision.worlds import SHIFTS, at_least, at_most, note, shifted, size

DROP = 0.15


# ---- the ledger ----------------------------------------------------------------------------------------------
def _fortnights(seed: int, broken: int, busy=None, area_moves=None, by=None):
    """Two areas with six tables each over two periods. `broken` tables start to fail more often, by 30 to 50 points.
    Returns the answers, the names of the broken tables and the areas that moved as a whole."""
    r = random.Random(seed)
    tables = [f"{d}.t{i}" for d in ("claims", "finance") for i in range(6)]
    bad = set(r.sample(tables, broken))
    rows, moved = [], []
    for d in ("claims", "finance"):
        how, much = r.choice(SHIFTS) if area_moves is None else area_moves
        base, react = r.uniform(0.05, 0.4), r.uniform(0.15, 0.6)
        if shifted(base, how, much) > base:
            moved.append(d)
        for t in [x for x in tables if x.startswith(d)]:
            own = min(0.9, max(0.02, base + r.uniform(-0.05, 0.1)))         # some tables are harder than others, before and after
            for late in (False, True):
                p = shifted(own, how, much) if late else own
                p = min(0.98, p + (by or r.uniform(0.3, 0.5))) if late and t in bad else p
                for _ in range(busy or r.choice([10, 40, 120])):
                    rows.append({"time": "2" if late else "1", "domain": d, "assets": [t], "satisfaction": 0.5, "failed": (r.random() < p) if r.random() < react else None})
    return rows, bad, moved


def test_most_reported_falls_are_real():
    """Worlds with none, one or two broken tables, most of them while their whole area moves as well."""
    n, named, wrong, quiet, areas, wrong_areas = size(400), 0, 0, 0, 0, 0
    for i in range(n):
        broken = i % 3
        rows, bad, moved = _fortnights(20_000_000 + i, broken)
        out = ledger.falls(rows, "2", DROP)
        tables = [f["asset"] for f in out if f["kind"] == "table"]
        named, wrong = named + len(tables), wrong + sum(t not in bad for t in tables)
        quiet += broken == 0 and bool(tables)
        fell = [f["asset"] for f in out if f["kind"] == "area"]
        areas += len(fell)
        wrong_areas += sum(a not in moved and not any(t.startswith(a) for t in bad) for a in fell)
    at_most("ledger: share of reported table falls that are not real", wrong, named, 0.10)
    at_most("ledger: share of reported area falls that are not real", wrong_areas, areas, 0.10)
    at_most("ledger: worlds with no broken table where one is named", quiet, sum(i % 3 == 0 for i in range(n)), 0.05)


def test_an_area_that_falls_as_a_whole_blames_no_table():
    n, area, blamed = size(300, 3_000), 0, 0
    for i in range(n):
        out = ledger.falls(_fortnights(21_000_000 + i, 0, busy=80, area_moves=("points", 0.35))[0], "2", DROP)
        area += {f["asset"] for f in out if f["kind"] == "area"} == {"claims", "finance"}
        blamed += any(f["kind"] == "table" for f in out)
    note("ledger: both falling areas are reported, 80 answers a table", area, n)
    at_most("ledger: a table is blamed for the fall of its area", blamed, n, 0.05)
    assert area / n > 0.9


def _daily(seed, days, per_day=1.5, breaks_on=None):
    """Reactions day by day to two areas of six tables. From `breaks_on` one of them fails 40 points more often."""
    r = random.Random(seed)
    rate = {f"{d}.t{i}": r.uniform(0.03, 0.45) for d in ("claims", "finance") for i in range(6)}
    return [[{"time": day, "domain": t.split(".")[0], "assets": [t], "satisfaction": 0.5, "failed": r.random() < min(0.98, p + (0.4 if breaks_on is not None and day >= breaks_on and t == "claims.t0" else 0))}
             for t, p in rate.items() for _ in range(int(per_day) + (r.random() < per_day % 1))] for day in range(days)]


def _today(days, today):
    return {(f["kind"], f["asset"]) for f in ledger.falls([x for d in days[today - 28:today] for x in d], today - 14, DROP)}


def test_false_alarms_in_a_workspace_where_nothing_ever_breaks():
    """The ledger is computed every day over two overlapping fortnights. How many falls does it invent in a year?"""
    years, raised = size(4, 100), 0
    for y in range(years):
        days, known = _daily(23_000_000 + y, 393), set()
        for today in range(28, 393):
            now = _today(days, today)
            raised, known = raised + len(now - known), now
    print(f"ledger: false alarms a year, twelve tables with about 21 reactions a fortnight each, computed daily: {raised / years:.1f} ({raised} in {years} years)")
    assert raised / years < 6


@pytest.mark.parametrize("per_day,least", [(0.7, 0.0), (1.5, 0.2), (5, 0.85)])
def test_a_broken_table_is_named_within_three_weeks(per_day, least):
    n, found = size(20, 1_000), 0
    for k in range(n):
        days = _daily(24_000_000 + k, 50, per_day, breaks_on=28)
        found += any(("table", "claims.t0") in _today(days, t) for t in range(30, 50))
    note(f"ledger: power over three weeks, one table fails 40 points more often, about {per_day * 14:.0f} reactions a fortnight", found, n)
    assert found / n >= least


@pytest.mark.parametrize("busy,least", [(20, 0.0), (60, 0.1), (200, 0.7)])
def test_a_broken_table_is_named(busy, least):
    """`least` is no target. It is set a little below what was measured, so that a later change cannot lose power unseen."""
    n, found = size(150, 2_000), 0
    for i in range(n):
        rows, bad, _ = _fortnights(22_000_000 + i, 1, busy=busy, area_moves=("points", 0.0), by=0.4)
        found += {f["asset"] for f in ledger.falls(rows, "2", DROP) if f["kind"] == "table"} == bad
    note(f"ledger: power, one table fails 40 points more often, {busy} answers in two weeks, 15% to 60% react", found, n)
    assert found / n >= least


def _answers(late, assets, fails, n, domain="claims"):
    return [{"time": "2" if late else "1", "domain": domain, "assets": assets, "satisfaction": 0.5, "failed": i < fails} for i in range(n)]


RULES = {"twice the failures": lambda p: 2 * p, "three times the odds": lambda p: 3 * p / (1 + 2 * p), "a third of the good answers lost": lambda p: 1 - 0.7 * (1 - p), "25 points more": lambda p: p + 0.25}


@pytest.mark.parametrize("rule", RULES)
def test_tables_that_start_far_apart_and_move_together_are_not_blamed(rule):
    """Six tables of one area that failed in 5% to 40% of answers before. All of them follow the same rule."""
    n, blamed = size(90, 3_000), 0
    for i in range(n):
        r, rows = random.Random(25_000_000 + i), []
        for t, p in enumerate([(0.05, 0.1, 0.1, 0.15, 0.2, 0.3), (0.05, 0.05, 0.08, 0.1, 0.3, 0.35), (0.3, 0.05, 0.05, 0.08, 0.35, 0.4)][i % 3]):
            for late in (False, True):
                rows += _answers(late, [f"t{t}"], sum(r.random() < (RULES[rule](p) if late else p) for _ in range([20, 60, 200][i // 3 % 3])), [20, 60, 200][i // 3 % 3])
        blamed += any(f["kind"] == "table" for f in ledger.falls(rows, "2", DROP))
    at_most(f"ledger: a table is blamed when all six follow one rule, {rule}", blamed, n, 0.05)


def test_the_largest_break_is_named_however_busy_the_tables_are():
    for n in (200, 1_500, 2_000, 4_000):
        rows = _answers(False, ["broken"], n // 20, n) + _answers(True, ["broken"], 9 * n // 10, n)
        for t in range(5):
            rows += _answers(False, [f"t{t}"], n // 5, n) + _answers(True, [f"t{t}"], n // 5, n)
        assert [f["asset"] for f in ledger.falls(rows, "2", DROP) if f["kind"] == "table"] == ["broken"], n


def test_what_it_takes_to_be_reported():
    """The level is 2%, not 5%, and four answers on a side are too few whatever they say."""
    assert 0.02 < stats.rose((10, 50), (19, 50)) < 0.05
    assert ledger.falls(_answers(False, ["t"], 10, 50) + _answers(True, ["t"], 19, 50), "2", DROP) == []
    assert stats.rose((0, 4), (4, 4)) < 0.02 and ledger.falls(_answers(False, ["t"], 0, 4) + _answers(True, ["t"], 4, 4), "2", DROP) == []
    assert [f["kind"] for f in ledger.falls(_answers(False, ["t"], 0, 5) + _answers(True, ["t"], 5, 5), "2", DROP)] == ["area"]


def test_one_angry_person_is_no_broken_table(store, cfg):
    """The same person complains thirty times about one answer. Everybody else is as content as before."""
    for late, days in ((False, 20), (True, 5)):
        _stored(store, days, ["a.one"], 4, 40, f"o{late}")
        _stored(store, days, ["a.rest"], 10, 100, f"r{late}")
    _stored(store, 4, ["a.one"], 30, 30, "angry")
    for i in range(30):
        store.update("turns_redacted", {"turn_id": f"angry{i}"}, {"person_hash": "p1"})
    assert ledger.compute(store, cfg)["alerts"] == []
    for i in range(30):
        store.update("turns_redacted", {"turn_id": f"angry{i}"}, {"person_hash": f"p{i}"})
    assert {a["asset"] for a in ledger.compute(store, cfg)["alerts"]} == {"a.one", "claims"}


def test_a_table_used_beside_the_broken_one_is_listed_and_not_blamed():
    rows = _answers(False, ["bad", "beside"], 15, 150) + _answers(True, ["bad", "beside"], 120, 150) + _answers(False, ["rest"], 30, 300) + _answers(True, ["rest"], 30, 300)
    rows += _answers(False, ["beside"], 6, 36) + _answers(True, ["beside"], 6, 36) + _answers(False, ["bad"], 9, 90) + _answers(True, ["bad"], 75, 90)
    out = [f for f in ledger.falls(rows, "2", DROP) if f["kind"] == "table"]
    assert [(f["asset"], f["with"]) for f in out] == [("bad", ["beside"])]


def test_silence_is_no_fall():
    quiet = [{**r, "failed": None} for r in _answers(True, ["t"], 0, 90)]
    assert ledger.falls(_answers(False, ["t"], 0, 90) + quiet + _answers(False, ["u"], 5, 50) + _answers(True, ["u"], 5, 50), "2", DROP) == []
    assert ledger.falls([], "2", DROP) == []


def _stored(store, days_ago, assets, bad, n, tag, domain="claims"):
    ids = [f"{tag}{i}" for i in range(n)]
    store.insert("turns_redacted", [{"turn_id": t, "time": util.ago(days=days_ago), "domain": domain, "cited_assets": assets, "status": "ok", "pattern_key": "k"} for t in ids])
    store.insert("scores", [{"turn_id": t, "satisfaction": 0.1 if i < bad else 0.9, "basis": ["thumb_down" if i < bad else "thumb_up"]} for i, t in enumerate(ids)])


def test_the_ledger_reports_both_kinds_apart_and_each_fall_once(store, cfg):
    for late, days in ((False, 20), (True, 5)):
        _stored(store, days, ["a.broken"], 45 if late else 5, 50, f"b{late}")
        _stored(store, days, ["a.fine"], 5, 100, f"f{late}")
        _stored(store, days, ["f.one"], 36 if late else 4, 40, f"1{late}", "finance")
        _stored(store, days, ["f.two"], 36 if late else 4, 40, f"2{late}", "finance")
    out = ledger.compute(store, cfg)["alerts"]
    assert {(a["kind"], a["asset"]) for a in out} == {("area", "claims"), ("table", "a.broken"), ("area", "finance")}
    assert all(a["message"].endswith(".") and a["trend"] < 0 and a["p_value"] <= 0.05 for a in out)
    rows = {r["asset"]: r for r in store.select("asset_trust")}
    assert rows["f.one"]["trust"] < 0.3 and rows["f.two"]["trust"] < 0.3            # a whole area that fails is not hidden by comparing it with itself
    assert rows["a.fine"]["trust"] > 0.8 and all(r["low"] <= r["trust"] <= r["high"] for r in rows.values())
    seen = store.count("alerts")
    ledger.compute(store, cfg)
    assert store.count("alerts") == seen == 3


# ---- the second looks ------------------------------------------------------------------------------------------
def _closed(store, i, confidence, wrong=False, days=1.0, skipped=True):
    store.insert("cases", {"case_id": f"c{i}", "state": "learn", "closed_at": util.ago(days=days, minutes=i % 1000), "planted": False, "note": None})
    store.insert("verdicts", {"verdict_id": f"v{i}", "case_id": f"c{i}", "verdict": "ai_wrong", "confidence": confidence, "rule": "r", "superseded": False, "skipped_review": skipped, "review_reasons": [], "created_at": util.ago(days=days)})
    return wrong


def _look(store, truth):
    """A person takes every second look that is waiting."""
    for s in store.select("audit_samples"):
        if not s["outcome"]:
            store.update("verdicts", {"verdict_id": s["verdict_id"]}, {"reviewer": "r@example.invalid", "review_outcome": "overturned" if truth[s["case_id"]] else "confirmed", "reviewed_at": util.iso()})


def test_every_case_has_the_chance_that_is_written_down(store, cfg):
    """400 draws from the same twenty cases: each is picked as often as its recorded probability says."""
    for i in range(20):
        _closed(store, i, 0.72 if i < 4 else 0.9)
    _closed(store, 50, 0.9, skipped=False)
    picks, said = Counter(), {}
    for k in range(400):
        store.delete("audit_samples", {"stratum": ("in", ["near", "clear"])})
        store.update_setting("audit.until", lambda _: None, "test")
        got = auditor.sample(store, cfg, share=0.4, rng=random.Random(k))
        assert len(got) == 8 == len(set(got))
        picks.update(got)
        said.update({s["case_id"]: s["probability"] for s in store.select("audit_samples")})
    assert "c50" not in picks                       # a person had already read it
    assert said["c0"] == 1.0 and said["c10"] == 0.25 and all(abs(picks[c] / 400 - p) < 4 * (p * (1 - p) / 400) ** 0.5 + 1e-9 for c, p in said.items())


def test_a_case_is_drawn_from_once_and_never_again(store, cfg):
    for i in range(30):
        _closed(store, i, 0.9)
    first = auditor.sample(store, cfg, rng=random.Random(1))
    assert len(first) == 3 and auditor.sample(store, cfg, rng=random.Random(2)) == [] and setting(store, "audit.queue") and set(setting(store, "audit.queue")) == set(first)
    for i in range(100, 105):
        store.insert("cases", {"case_id": f"c{i}", "state": "learn", "closed_at": util.iso(), "planted": False})
        store.insert("verdicts", {"verdict_id": f"v{i}", "case_id": f"c{i}", "verdict": "ai_wrong", "confidence": 0.9, "rule": "r", "superseded": False, "skipped_review": True, "created_at": util.iso()})
    assert set(auditor.sample(store, cfg, rng=random.Random(3))) <= {f"c{i}" for i in range(100, 105)}


def test_only_the_random_looks_speak_for_the_verdicts_nobody_read(store, cfg):
    truth = {f"c{i}": _closed(store, i, 0.9, wrong=i < 3) for i in range(40)}
    for i in range(100, 130):                       # cases people read because they looked doubtful, and mostly overturned
        _closed(store, i, 0.4, skipped=False)
        store.update("verdicts", {"verdict_id": f"v{i}"}, {"reviewer": "r@example.invalid", "review_outcome": "overturned", "reviewed_at": util.iso()})
    auditor.sample(store, cfg, share=1.0, rng=random.Random(1))
    _look(store, truth)
    auditor.run(store, cfg)
    out = auditor.report(store, cfg)
    assert out["overturn_rate"] > 0.4 and out["escapes"]["rate"] == pytest.approx(3 / 40, abs=1e-3) and (out["escapes"]["wrong"], out["escapes"]["decided"]) == (3, 40)
    assert all(s["outcome"] for s in store.select("audit_samples"))


def _sampled(store, i, wrong, probability):
    store.insert("verdicts", {"verdict_id": f"v{i}", "case_id": f"c{i}", "verdict": "ai_wrong", "confidence": 0.9, "rule": "r", "superseded": False, "skipped_review": True, "reviewer": "r@example.invalid",
                              "review_outcome": "overturned" if wrong else "confirmed", "reviewed_at": util.iso(), "created_at": util.iso()})
    store.insert("audit_samples", {"sample_id": f"s{i}", "verdict_id": f"v{i}", "case_id": f"c{i}", "stratum": "near", "probability": probability, "drawn_at": util.iso()})


def test_each_look_speaks_for_as_many_as_its_chance_says(store, cfg):
    """Ten looks from a group read in full, all wrong, and ten that stand for ten each, all right: 10 of 110."""
    for i in range(20):
        _sampled(store, i, i < 10, 1.0 if i < 10 else 0.1)
    e = auditor.escapes(store, cfg)
    assert e["rate"] == pytest.approx(10 / 110, abs=1e-3) and e["low"] < e["rate"] < e["high"]


def test_one_mistake_in_a_few_looks_is_no_alarm(store, cfg):
    for i in range(10):
        _sampled(store, i, i == 0, 1.0)
    out = auditor.report(store, cfg)
    assert out["escapes"]["rate"] == 0.1 > out["escapes"]["target"] and not out["escape_alarm"]
    for i in range(10, 14):
        _sampled(store, i, True, 1.0)
    assert auditor.report(store, cfg)["escape_alarm"]


def test_the_range_for_escapes_covers_the_true_rate(cfg):
    from core.store import SqliteStore
    n, high, low = size(80, 2_000), 0, 0
    for k in range(n):
        r, store = random.Random(30_000_000 + k), SqliteStore(":memory:")
        store.ensure_schema()
        near, clear = r.uniform(0, 0.3), r.uniform(0, 0.1)
        cases = r.randint(40, 200)
        truth = {}
        for i in range(cases):
            conf = 0.75 if r.random() < 0.3 else 0.9
            truth[f"c{i}"] = _closed(store, i, conf, wrong=r.random() < (near if conf < 0.8 else clear))
        auditor.sample(store, cfg, share=0.2, rng=r)
        _look(store, truth)
        e, true = auditor.escapes(store, cfg), sum(truth.values()) / cases
        high += true <= e["high"]
        low += e["low"] <= true
    at_least("audit: the escape rate lies below its upper bound", high, n, 0.93)
    at_least("audit: the escape rate lies above its lower bound", low, n, 0.93)


# ---- what the second looks lead to -------------------------------------------------------------------------------
def _verdict(store, i, confidence, outcome, skipped, drawn=None, reasons=()):
    store.insert("verdicts", {"verdict_id": f"v{i}", "case_id": f"c{i}", "verdict": "ai_wrong", "confidence": confidence, "rule": f"r{i}", "superseded": False, "skipped_review": skipped,
                              "review_reasons": list(reasons), "reviewer": "r@example.invalid" if outcome else None, "review_outcome": outcome, "reviewed_at": util.iso(), "created_at": util.iso()})
    if drawn:
        store.insert("audit_samples", {"sample_id": f"s{i}", "verdict_id": f"v{i}", "case_id": f"c{i}", "stratum": "clear", "probability": drawn, "drawn_at": util.iso()})


def test_mistakes_people_were_going_to_read_anyway_do_not_raise_the_threshold(store, cfg):
    for i in range(30):
        _verdict(store, i, 0.8, "overturned", skipped=False, reasons=["contradiction"])
    assert learning.propose(store, cfg) == 0
    _verdict(store, 100, 0.8, "overturned", skipped=True)
    _verdict(store, 101, 0.85, "overturned", skipped=True)
    assert learning.propose(store, cfg) == 1
    p = store.select("proposals")[0]
    assert p["change"]["from"] == 0.7 and p["change"]["to"] == 0.86 and p["replay"]["overturns_caught"] == 2


def test_the_threshold_comes_down_only_when_that_is_shown_to_be_safe(store, cfg):
    for i in range(100):
        _verdict(store, i, 0.9, "confirmed", skipped=True, drawn=0.5)
    for i in range(100, 130):
        _verdict(store, i, 0.67, "confirmed", skipped=False)
    assert learning.propose(store, cfg) == 0                # 130 without a mistake still allow 2.3%
    for i in range(130, 230):
        _verdict(store, i, 0.67, "confirmed", skipped=False)
    assert learning.propose(store, cfg) == 1
    p = store.select("proposals")[0]
    assert p["change"] == {"from": 0.7, "to": 0.65} and p["replay"]["extra_reviews"] == -130 and p["evidence"]["shown"]["upper"] <= 0.02


def test_the_threshold_rarely_comes_down_when_it_should_not(cfg):
    """Verdicts below the threshold are wrong a little more often than the target allows."""
    n, lowered = size(1500, 10_000), 0
    for k in range(n):
        r = random.Random(40_000_000 + k)
        rows = [{"verdict_id": f"v{i}", "case_id": f"c{i}", "verdict": "ai_wrong", "rule": "r", "confidence": 0.9 if i < 200 else 0.67, "skipped_review": i < 200, "review_reasons": [],
                 "review_outcome": "overturned" if r.random() < 0.021 else "confirmed"} for i in range(400)]
        looked = [v for v in rows if v["skipped_review"]]
        store = _Fixed([{"verdict_id": v["verdict_id"], "probability": 0.5} for v in looked])
        change = learning._threshold_change(store, cfg, rows, looked)
        lowered += bool(change and change[0]["to"] < 0.7)
    at_most("threshold: lowered although the error rate is above the target", lowered, n, 0.05)


class _Fixed:
    def __init__(self, samples):
        self.samples = samples

    def select(self, table, *a, **k):
        return self.samples if table == "audit_samples" else []

    def get(self, *a):
        return None
