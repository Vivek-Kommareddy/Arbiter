"""Long lists: how many rows a page gets, that they are the newest or the heaviest ones, and that the full number is still told."""
from datetime import timedelta

import pytest

from app.backend import agents_view, exchange, views
from core import certified, dossier, health, reconcile, util
from core.platform import get_platform
from jobs import run as jobs_run
from tests.behaviour.desk import START, Board


def minute(k):
    return util.iso(START + timedelta(minutes=k))


def many(b, table, n, **row):
    """`n` rows a minute apart, the newest last. A value that is a function is asked for each."""
    return [b.add(table, **{k: v(i) if callable(v) else v for k, v in row.items()}) for i in range(n)]


def board(**flags):
    b = Board(**flags)
    util.set_now(START + timedelta(days=1))
    return b


# ---- the desk -----------------------------------------------------------------------------------------------------------------
def test_the_desk_reads_the_newest_of_each_kind():
    b = board()
    c = b.case()
    fixes = lambda n, state, **more: [f["fix_id"] for f in many(b, "fixes", n, case_id=c["case_id"], type="ontology_page", state=state, created_at=minute, **more)]  # noqa: E731
    waiting, held, decided = fixes(503, "awaiting_approval"), fixes(502, "approved", decided_at=minute), fixes(43, "verified", decided_at=minute)
    out = views.desk(b.store, b.cfg)
    assert {f["fix_id"] for f in out["waiting"]} == set(waiting[3:]) and {f["fix_id"] for f in out["held"]} == set(held[2:])
    assert [f["fix_id"] for f in out["decided"]] == decided[:2:-1] and (out["counts"]["waiting"], out["counts"]["held"]) == (500, 500)


def test_the_operations_page_shows_the_newest_entries_and_fourteen_days_of_cost():
    b = board()
    for k in range(85):
        b.add("activity_log", activity_id=f"a{k}", time=minute(k), actor="intake", action="intake.run", subject="", detail={}, cost=0.0104)
    b.add("activity_log", activity_id="old", time=util.ago(days=13), actor="intake", action="intake.run", subject="", detail={}, cost=1.0)
    b.add("activity_log", activity_id="older", time=util.ago(days=14, minutes=1), actor="intake", action="intake.run", subject="", detail={}, cost=5.0)
    for k in range(103):
        b.add("alerts", alert_id=f"al{k}", kind="k", message="m", seen=False, time=minute(k))
    out = views.ops(b.store, b.cfg, get_platform(b.cfg, b.store))
    assert [a["activity_id"] for a in out["activity"]] == [f"a{k}" for k in range(84, 4, -1)] and len(out["alerts"]) == 100
    cost = {d["date"]: d["cost"] for d in out["cost"]}
    assert len(cost) == 14 and (cost["2026-11-02"], cost["2026-10-21"], sum(cost.values())) == (0.88, 1.0, 1.88)
    assert [(r["runs"], r["cost"]) for r in out["agents"] if r["agent"] == "intake"] == [(86, pytest.approx(1.85, abs=0.01))]


# ---- the agents' pages ----------------------------------------------------------------------------------------------------------
def test_the_agents_board_and_console_show_the_newest():
    b = board()
    many(b, "messages", 83, kind="handoff", case_id=lambda k: f"c{k}", sender="friday", payload={"steps": 3, "cost": 0.1234}, time=minute, seq=lambda k: k)
    many(b, "messages", 23, kind="learn", case_id=None, sender="friday", payload={}, time=minute, seq=lambda k: k)
    many(b, "guard_events", 63, time=minute, agent="reader", action="refused", detail={})
    threads = agents_view.board(b.store)["threads"]
    assert [t["case_id"] for t in threads] == [f"c{k}" for k in range(82, 2, -1)]
    out = agents_view.console(b.store, b.cfg)
    assert [g["time"] for g in out["guard"]] == [minute(k) for k in range(62, 2, -1)]
    assert (out["stats"]["avg_steps"], out["stats"]["avg_cost"], out["stats"]["investigations"]) == (3.0, 0.12, 83)


def test_the_conversation_of_the_agents_is_its_newest_part():
    b = board()
    many(b, "messages", 153, kind="learn", case_id=None, sender="friday", payload={}, time=minute, seq=lambda k: k)
    assert [m["time"] for m in agents_view.board(b.store)["messages"]] == [minute(k) for k in range(3, 153)]


def test_every_threshold_from_a_half_up_is_tried_on_the_labelled_set():
    from agents.friday import agent as friday  # noqa: F401
    b = board()
    f = {"claim": "answer_correct", "agent": "verifier", "value": {"answer_value": 1.0, "verified_value": 1.0}, "confidence": 0.9}
    b.add("eval_set", label="no_fault", source="reviewed", findings=[f], frozen_at=util.iso())
    out = agents_view.quality(b.store, b.cfg)
    assert [s["threshold"] for s in out["sweep"]] == [0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95] and [s["threshold"] for s in out["sweep"] if s["current"]] == [b.cfg.threshold("review_confidence")]


def test_the_learning_page_shows_the_newest_runs_changes_and_lessons():
    b = board()
    many(b, "messages", 23, kind="learn", case_id="c", sender="friday", payload={}, time=minute, seq=lambda k: k)
    many(b, "eval_runs", 64, subject="current", time=minute, metrics=lambda k: {"n": k + 1, "accuracy": 0.9}, passed=True, reasons=[], label="l")
    many(b, "activity_log", 33, action="verdict.overturned", actor="p", subject=lambda k: f"c{k}", detail={}, time=minute)
    counts = {"wrong_source": 30, "wrong_filter": 20, "wrong_join_grain": 10, "lost_context": 5}
    b.add("memory", kind="prior", scope="finance", value={"ai_wrong:" + k: n for k, n in counts.items()}, weight=65)
    out = agents_view.learning(b.store, b.cfg)
    assert [r["time"] for r in out["recent"]] == [minute(k) for k in range(22, 2, -1)] and [r["n"] for r in out["trend"]] == list(range(25, 65))
    assert [r["subject"] for r in out["changes"]] == [f"c{k}" for k in range(32, 2, -1)]
    shift = out["priors"][0]["shift"]
    assert len(shift) == 5 and shift[0]["hypothesis"] == "ai_wrong:wrong_source" and shift[0]["learned"] > shift[0]["design"] and [abs(s["learned"] - s["design"]) for s in shift] == sorted((abs(s["learned"] - s["design"]) for s in shift), reverse=True)
    assert all(v == round(v, 3) for s in shift for v in (s["design"], s["learned"])) and any(v != round(v, 2) for s in shift for v in (s["design"], s["learned"]))
    assert [r["time"] for r in agents_view.quality(b.store, b.cfg)["history"]] == [minute(k) for k in range(63, 3, -1)]


def test_which_findings_an_agent_is_cited_for():
    b = board()
    made = {"answer_incorrect": 4, "source_healthy": 3, "definition_match": 2, "answer_correct": 1}
    for claim, n in made.items():
        for _ in range(n):
            c = b.case()
            f = b.add("findings", case_id=c["case_id"], agent="verifier", claim=claim, value={}, confidence=0.9)
            b.verdict(c, contributing=[f["finding_id"]], support={"for": [claim], "against": []})
    claims = exchange.contribution(b.store)["verifier"]["claims"]
    assert len(claims) <= 3 and [c["verdicts"] for c in claims] == sorted((c["verdicts"] for c in claims), reverse=True)


# ---- the system's health -----------------------------------------------------------------------------------------------------------
def test_the_health_page_names_fifty_and_counts_all():
    b = board()
    many(b, "work", 53, kind="advance", subject=lambda k: f"c{k}", state="dead", updated_at=minute, attempts=4)
    many(b, "work", 54, kind="advance", subject=lambda k: f"w{k}", state="queued", waiting_on="genie", created_at=minute, attempts=1)
    many(b, "fixes", 23, state="watching", case_id="c", watch_until=minute)
    out = health.snapshot(b.store, b.cfg)
    assert [w["case_id"] for w in out["set_aside"]] == [f"c{k}" for k in range(52, 2, -1)] and out["queue"]["set_aside"] == 53
    assert [w["case_id"] for w in out["waiting_for"]] == [f"w{k}" for k in range(50)] and out["queue"]["waiting_on_a_dependency"] == 54
    assert (out["watches"]["ended_not_read"], len(out["watches"]["fixes"]), out["watches"]["longest_hours"]) == (23, 20, 24.0)


def test_when_intake_last_ran_is_found_behind_runs_that_read_nothing():
    b = board()
    for k, skipped in enumerate([False, True, True, True, True]):
        b.add("activity_log", action="intake.run", actor="intake", subject="", time=minute(k), detail={"skipped": skipped})
    assert health.snapshot(b.store, b.cfg)["intake"]["minutes_since_last_run"] == 24 * 60
    for seconds, said in ((90, 1.5), (200, 3.3)):
        b.add("activity_log", action="intake.run", actor="intake", subject="", time=util.iso(util.now() - timedelta(seconds=seconds)), detail={})
        assert health.snapshot(b.store, b.cfg)["intake"]["minutes_since_last_run"] in (said, 1.5)


# ---- jobs --------------------------------------------------------------------------------------------------------------------------
def test_what_was_put_right_and_what_was_not(monkeypatch):
    b, done = board(), []
    monkeypatch.setattr(reconcile, "RULES", ["cases_move_on", "no_send_is_left_undecided"])
    monkeypatch.setattr(reconcile._Run, "cases_move_on", lambda self: [(f"s{k}", lambda: done.append(1)) for k in range(53)])
    monkeypatch.setattr(reconcile._Run, "no_send_is_left_undecided", lambda self: [(f"p{k}", None) for k in range(23)])
    out = reconcile.run(b.store, b.cfg, get_platform(b.cfg, b.store))
    assert len(done) == 53 and out["repaired"] == {"cases_move_on": 53} and out["broken"] == {"no_send_is_left_undecided": [f"p{k}" for k in range(20)]}
    assert b.log("reconcile.repaired")[0]["detail"] == {"subjects": [f"s{k}" for k in range(50)], "count": 53} and "(23)" in b.alerts("invariant_broken")[0]["message"]


def test_the_redaction_audit_names_the_newest_twenty_five():
    b = board()
    many(b, "turns_redacted", 64, question=lambda k: "Ask Jozefina Okaforska about 4417123456" if k % 2 else "what was net revenue", answer="5", time=minute, turn_id=lambda k: f"t{k}")
    out = jobs_run.redaction_audit(b.store, b.cfg)
    assert (out["turns_checked"], out["with_something_left"], out["share"]) == (64, 32, 0.5) and out["open_these_as_a_reviewer"] == [f"t{k}" for k in range(63, 13, -2)]
    out = jobs_run.redaction_audit(b.store, b.cfg, sample=3)
    assert (out["turns_checked"], out["with_something_left"], out["share"]) == (3, 2, 0.6667)


# ---- what one page of a case holds ----------------------------------------------------------------------------------------------------
def test_a_case_page_shows_the_leading_causes_and_the_worst_variants():
    from core import reasoning
    b = board()
    c = b.case(state="act")
    b.verdict(c)
    names = [h for h in reasoning.HYPOTHESES][:18]
    share = [0.4, 0.2, 0.12, 0.08, 0.05, 0.04, 0.02] + [0.01] * 9 + [0.0] * 2
    b.add("beliefs", case_id=c["case_id"], step=1, posterior=dict(zip(names, share)), top=names[0])
    for k in range(40):
        for judged in ("pass", "fail", "fail" if k % 4 == 0 else "pass"):
            b.add("reruns", case_id=c["case_id"], purpose="hunt", question=f"variant {k}", variant_kind="wording" if k < 30 else "period", judge=judged, answer="5", answer_value=5.0, expected_value=6.0)
    c = b.store.get("cases", c["case_id"])
    d = dossier.build(b.store, b.cfg, c, [], b.store.select("verdicts", {"case_id": c["case_id"]}))
    assert [x["hypothesis"] for x in d["decision"]["belief"]] == names[:6] and d["decision"]["ruled_out"] == names[7:15]
    shown = d["reach"]["variants"] if "reach" in d else d["region"]["variants"]
    assert len(shown) == 36 and [v["fails"] for v in shown] == [True] * 10 + [False] * 26 and {(v["runs"], v["failed"]) for v in shown} == {(3, 2), (3, 1)} and {v["kind"] for v in shown[10:17]} == {"period"}


# ---- what is taken from a reply ---------------------------------------------------------------------------------------------------------
def test_no_more_than_twenty_definitions_of_one_reply():
    item = lambda k: {"id": f"m{k}", "name": f"metric {k}", "source": "cat.gold.revenue", "measure": "amount", "aggregate": "sum"}  # noqa: E731
    assert len(certified.certified({"definitions": [item(k) for k in range(23)]})) == 20 == len(certified.certified({"definitions": [item(k) for k in range(20)]}))
