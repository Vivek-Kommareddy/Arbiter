"""Every figure on the overview, counted a second time from the rows themselves, over stores filled at random."""
import os
import random
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.backend import views
from core import util
from core.config import Config
from product import stores

DEEP = os.environ.get("ARBITER_DEEP") == "1"
CFG = Config.load()
FINISHED = ("close", "learn")


class Quiet:
    def changes(self, *_): return []


def counted(rows, now):
    """By hand: plain loops over the rows, one figure at a time. Nothing here is taken from the code."""
    since = (now - timedelta(days=30)).isoformat().replace("+00:00", "")[:23]
    late = lambda t: t is not None and t >= since           # noqa: E731
    recent = {t["turn_id"]: t for t in rows["turns_redacted"] if late(t["time"])}
    thumb = {s["turn_id"]: s for s in rows["signals"] if s["turn_id"] in recent}
    score = {s["turn_id"]: s["satisfaction"] for s in rows["scores"] if s["turn_id"] in recent}
    cases = {c["case_id"]: c for c in rows["cases"] if not c["planted"]}
    verdict = {v["case_id"]: v for v in rows["verdicts"]}
    n = lambda it: sum(1 for x in it if x)       # noqa: E731
    kpis = {"turns": len(recent), "satisfaction": round(sum(score.values()) / len(score), 3), "thumbs_down": n(s["thumb"] == "down" for s in thumb.values()), "thumbs_up": n(s["thumb"] == "up" for s in thumb.values()),
            "proposals_waiting": 0, "open_cases": n(c["state"] not in FINISHED for c in cases.values()), "awaiting_review": n(c["state"] == "review" for c in cases.values()),
            "awaiting_approval": n(f["state"] == "awaiting_approval" for f in rows["fixes"]), "closed": n(c["state"] in FINISHED and late(c["closed_at"]) for c in cases.values()),
            "closed_ever": n(c["state"] in FINISHED for c in cases.values()), "recalls_pending": n(r["state"] == "awaiting_signoff" for r in rows["recalls"]),
            "silent_failures": n(c["trigger"] == "silent_failure" and late(c["opened_at"]) for c in cases.values()),
            **{k: n(a["decision"] == "approved" and a["mode"] == m and late(a["time"]) for a in rows["approvals"]) for k, m in (("approved_by_person", "manual"), ("approved_auto", "auto"))}}
    spend = sum(a["cost"] for a in rows["activity_log"] if late(a["time"]))
    trusted = n(x >= 0.7 for x in score.values())
    sent = [r for r in rows["recalls"] if r["state"] in ("notified", "acknowledged") and late(r["notified_at"])]
    value = {"days": 30, "turns": len(recent), "trusted_answers": trusted, "spend": round(spend, 2), "cost_per_trusted_answer": round(spend / trusted, 4) if trusted else None, "recall_notices_sent": len(sent),
             "recall_notices_read": n(r["state"] == "acknowledged" for r in sent), "decisions_protected": len(sent), "recalls_pending": kpis["recalls_pending"],
             "settled_without_analyst": n(cases.get(i, {}).get("state") in FINISHED and not v["reviewer"] and v["verdict"] != "unresolved" and late(v["created_at"]) for i, v in verdict.items()),
             "valued_answers": n(s["thumb"] == "up" and s["impact_tier"] >= 2 for s in thumb.values())}
    totals, mix = {}, {}
    for i, v in verdict.items():
        if i in cases:
            totals[v["verdict"]] = totals.get(v["verdict"], 0) + 1
            day = date.fromisoformat(cases[i]["opened_at"][:10])
            mix.setdefault((day - timedelta(days=day.weekday())).isoformat(), []).append(v["verdict"])
    return kpis, value, totals, mix, {s: n(c["state"] == s for c in cases.values()) for s in {c["state"] for c in cases.values()}}, recent, thumb, score


@pytest.mark.parametrize("seed", range(60 if DEEP else 6))
def test_every_figure_of_the_overview_is_what_the_rows_say(seed):
    rng, s = random.Random(seed), stores.empty()
    rows = stores.fill(s, rng.choice([30, 90, 200]), rng, days=rng.choice([20, 45, 90]))
    got = views.overview(s, CFG, Quiet())
    kpis, value, totals, mix, states, recent, thumb, score = counted(rows, datetime.now(timezone.utc))
    assert got["kpis"] == kpis
    assert got["value"] == value
    assert got["verdict_totals"] == totals
    assert {x["state"]: x["count"] for x in got["states"] if x["count"]} == states
    assert len(got["verdict_mix"]) == 8
    for w in got["verdict_mix"]:
        assert {k: v for k, v in w.items() if k != "week" and v} == {k: mix.get(w["week"], []).count(k) for k in set(mix.get(w["week"], []))}
    for d in got["trend"][1:]:              # the first day is cut by the time of day the window starts
        there = [t for t in recent if recent[t]["time"][:10] == d["date"]]
        marks = [score[t] for t in there if t in score]
        assert (d["turns"], d["down"], d["up"]) == (len(there), sum(thumb[t]["thumb"] == "down" for t in there), sum(thumb[t]["thumb"] == "up" for t in there))
        assert d["satisfaction"] == (pytest.approx(sum(marks) / len(marks), abs=0.00051) if marks else None)
    real = [c for c in rows["cases"] if not c["planted"]]
    assert [c["case_id"] for c in got["recent"]] == [c["case_id"] for c in sorted(real, key=lambda c: (c["updated_at"], c["case_id"]), reverse=True)[:6]]
    problems: dict = {}         # one line for one problem: the same metric going wrong for the same cause
    for c in real:
        if c["state"] not in FINISHED:
            problems.setdefault((c.get("metric"), c["cause"], c["sub_cause"]) if c.get("metric") and c["cause"] else c["case_id"], []).append(c["priority"])
    assert [c["priority"] for c in got["first"]] == sorted(map(max, problems.values()), reverse=True)[:6] and all(c["state"] not in FINISHED for c in got["first"])
    of = {c["case_id"]: c for c in real}
    assert all(c["alike"] + 1 == max(len(p) for k, p in problems.items() if k in (c["case_id"], tuple(of[c["case_id"]].get(x) for x in ("metric", "cause", "sub_cause")))) for c in got["first"])
    assert (set(got["kpis"]) | set(got["value"]) | {"trend", "verdict_mix", "verdict_totals", "states", "demand"}) - {"days"} == set(got["windows"]), "a figure without the time it covers"


def test_the_same_problem_stands_once_in_the_first_line():
    """Six people who ran into one failure are one line, its weightiest case, with the number of the others."""
    s = stores.empty()
    stores.fill(s, 30, random.Random(3))
    s._run("DELETE FROM cases", [])
    base = {"state": "review", "trigger": "thumbs_down", "planted": False, "turn_ids": [], "opened_at": util.iso(), "updated_at": util.iso(), "cause": "ai_wrong"}
    s.insert("cases", [{**base, "case_id": f"case_{m}{i}", "metric": m, "sub_cause": "wrong_filter", "priority": p + i} for m, p, n in (("revenue", 50, 6), ("denials", 20, 2)) for i in range(n)]
             + [{**base, "case_id": "case_x", "metric": "revenue", "sub_cause": "wrong_source", "priority": 5.0}, {**base, "case_id": "case_y", "metric": None, "cause": None, "sub_cause": None, "priority": 1.0}, {**base, "case_id": "case_z", "metric": None, "cause": None, "sub_cause": None, "priority": 0.5}])
    assert [(c["case_id"], c["alike"]) for c in views.overview(s, CFG, Quiet())["first"]] == [("case_revenue5", 5), ("case_denials1", 1), ("case_x", 0), ("case_y", 0), ("case_z", 0)]


def test_a_table_is_fresh_on_every_page_or_on_none():
    """Without an age nobody knows whether it is fresh, whatever the platform says: the ledger and the owner's inbox say the same."""
    s, ages = stores.empty(), {"a": None, "b": 3.0, "c": 300.0}
    s.insert("asset_trust", [{"asset": a, "asset_type": "table", "period": "p", "trust": .5, "low": .4, "high": .6, "trend": 0.0, "volume": 1, "computed_at": util.iso()} for a in ages])
    health = type("P", (Quiet,), {"asset_health": lambda _, a, at: SimpleNamespace(owner="x", fresh=ages[a] != 300.0, age_hours=ages[a])})()
    want = {"a": None, "b": True, "c": False}
    assert {a["asset"]: a["fresh"] for a in views.ledger_view(s, CFG, health)["assets"]} == want
    assert {a["asset"]: a["fresh"] for o in views.inbox(s, CFG, health)["owners"] for a in o["assets"]} == want


def test_an_empty_workspace_shows_no_invented_figure():
    got = views.overview(stores.empty(), CFG, Quiet())
    assert got["kpis"]["satisfaction"] is None and got["value"]["cost_per_trusted_answer"] is None and got["first"] == [] and all(d["satisfaction"] is None for d in got["trend"])
    assert not any(v for k, v in {**got["kpis"], **got["value"]}.items() if k != "days")


def test_the_overview_of_many_cases_stays_quick():
    """What made it slow was work for each row that grew with the number of rows. Twice the cases must not take four times as long."""
    import time
    took = []
    for n in ((5000, 20000) if DEEP else (1000, 4000)):
        s = stores.empty()
        stores.fill(s, n, random.Random(1))
        t = time.process_time()
        views.overview(s, CFG, Quiet())
        took.append(time.process_time() - t)
    print(f"\n{took[0]:.2f} s, four times the cases {took[1]:.2f} s")
    assert took[1] < 10 * max(took[0], 0.05), took
