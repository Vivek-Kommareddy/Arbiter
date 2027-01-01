"""Invented months in which things go wrong: outages, sends that fail, agents suspended, people who take note. Drawn from a seed."""
import random
from datetime import timedelta

from core import util
from core.log import set_setting

DEPS, AGENTS, ERRORS = ("genie_one", "ontology", "warehouse"), ("tracer", "verifier", "friday"), ("TimeoutError", "KeyError", "lease expired")


def month(store, seed: int) -> None:
    rng, rows, count, now = random.Random(seed), {t: [] for t in ("activity_log", "alerts", "work", "fixes", "agent_health", "eval_runs")}, iter(range(10 ** 6)), util.now()
    busy = rng.choice((1, 3, 9))
    hours = lambda most=24 * 40: util.iso(now - timedelta(hours=rng.uniform(0.02, most)))  # noqa: E731
    act = lambda name_, about="", at=None, actor="arbiter", **detail: rows["activity_log"].append({"activity_id": f"a{next(count)}", "time": at or hours(), "actor": actor, "action": name_, "subject": about, "detail": detail or None, "cost": round(rng.random(), 3)})  # noqa: E731
    alert = lambda kind, message, subject="", at=None: rows["alerts"].append({"alert_id": f"l{next(count)}", "kind": kind, "message": message, "subject": subject, "time": at or hours(), "seen": rng.random() < 0.4})  # noqa: E731
    some = lambda p: rng.random() < p  # noqa: E731
    burst = hours(200)
    for n in range(rng.randrange(0, 4 * busy)):
        case, error, at = f"case_{n}", rng.choice(ERRORS), burst if some(0.6) else hours()
        for action, detail in (("work.retry", {"attempts": 2, "error": error, "retry_in_seconds": 60}), ("work.lease_expired", {"attempts": 3}), ("work.dead", {"attempts": 4, "error": error}), ("work.requeued", {})):
            if some(0.7):
                act(action, case, at if action == "work.dead" else None, **detail)
        if some(0.5):
            rows["work"].append({"work_id": f"w{n}", "kind": rng.choice(("advance", "advance", "check")), "subject": case, "state": rng.choice(("dead", "dead", "queued")), "error": rng.choice((error, None)), "attempts": 4, "updated_at": rng.choice((at, None)), "waiting_on": rng.choice((*DEPS, None)), "created_at": hours()})
        if some(0.3):
            alert("work_dead", f"{case} was set aside", rng.choice((case, "")))
    for n in range(rng.randrange(0, 4 * busy)):
        fix, error = f"fix_{n}", rng.choice(ERRORS)
        for action, detail in (("fix.handoff_failed", {"error": error, "tries": 2}), ("fix.handoff_interrupted", {}), ("fix.handoff_retried", {}), ("fix.handed_off", {"target": "the wiki"})):
            if some(0.5):
                act(action, fix, burst if some(0.5) else None, **detail)
        if some(0.8):
            rows["fixes"].append({"fix_id": fix, "case_id": f"case_{n}", "title": f"Fix {n}", "type": "ontology_note", "state": rng.choice(("failed", "failed", "sending", "approved", "check_at_target", "handed_off")), "handoff_ref": rng.choice((None, "interrupted", f"error: {error}", hours(3))),
                                  "undo": rng.choice((None, {"handoff_tries": 1}, {"handoff_tries": 5})), "decided_at": rng.choice((None, hours(5))), "created_at": hours()})
        if some(0.3):
            alert(rng.choice(("handoff_failed", "handoff_interrupted")), f"{fix} was not sent", rng.choice((fix, "")))
    for agent in AGENTS:
        for _ in range(rng.randrange(0, 2 + busy)):
            act("guard." + rng.choice(("off_charter", "no_evidence")), rng.choice(("case_1", "x")), agent=agent, action=rng.choice(("suspended", "finding_dropped", None)))
        if some(0.3):
            act("agent.suspended", agent, actor="admin", reason="odd output")
        if some(0.3):
            act("agent.reinstated", agent, actor="admin", reason="looked at")
        if some(0.3):
            alert("agent_suspended", f"FRIDAY suspended the {agent} agent." if some(0.8) else "An agent was suspended.")
        if some(0.6):
            rows["agent_health"].append({"agent": agent, "state": rng.choice(("active", "suspended")), "reason": rng.choice((None, "suspended_by_admin", "off_charter")), "updated_at": hours()})
    for action in ("stop_switch.on", "stop_switch.off", "intake.run", "intake.skipped", "backup.restored", "alerts.seen"):
        for _ in range(rng.choice((0, 0, 1, 2))):
            act(action, rng.choice(("", "b1")), actor=rng.choice(("admin", "intake")), **{"intake.run": {"turns": 5, "cases_opened": 2}, "intake.skipped": {"skipped": "the stop switch was on"}, "backup.restored": {"made_at": hours(), "check_at_target": ["fix_1"]}, "alerts.seen": {"count": 3}}.get(action, {"reason": "a look"}))
    for on in rng.choice(((), (True,), (True, False))):
        act("setting.changed", "safe_mode", value={"on": on, "reason": "the checker is away"})
    for dep in DEPS:
        for action, detail in (("breaker.opened", {"failures": 5}), ("breaker.closed", {"minutes": 12, "released": 2})):
            if some(0.4):
                act(action, dep, **detail)
        if some(0.3):
            alert("dependency_down", f"{dep} does not answer", dep)
    for kind in ("auto_suspended", "service_target", "planted_missed", "overturn_rate", "trust_drop", "eval_regression", "invariant_broken", "safe_mode", "something_new"):
        for _ in range(rng.choice((0, 0, 0, 1, 2))):
            alert(kind, {"auto_suspended": "Auto mode for ontology note returned to manual: a regression", "service_target": rng.choice(("Service target missed: Oldest waiting case is 9 against", "Service target missed: Cases set aside after every retry failed is 2", "odd"))}.get(kind, "Something happened."), rng.choice(("case_1", "")))
    for name in ("approval.auto_suspended", "approval.mode_set", "reconcile.repaired"):
        if some(0.4):
            act(name, "ontology_note", reason="a regression", mode=rng.choice(("auto", "manual")), subject="case_1", count=2)
    for _ in range(rng.randrange(0, 3)):
        ok, at = some(0.5), hours()
        rows["eval_runs"].append({"run_id": f"e{next(count)}", "subject": rng.choice(("current", "other")), "passed": ok, "reasons": [] if ok else ["accuracy fell by 4 points"], "time": at})
        act("eval.run", "e1", at, subject="current", passed=ok, accuracy=0.9, escaped=1, n=40)
    for table, some_rows in rows.items():
        if some_rows:
            store.insert(table, some_rows)
    if some(0.3):
        set_setting(store, "stop_switch", {"on": True, "at": hours(50), "by": "admin", "reason": rng.choice(("", "a look"))}, "admin")
    if some(0.3):
        set_setting(store, "safe_mode", {"on": True, "at": hours(50), "reason": "the checker is away"}, "pulse")
    if some(0.4):
        set_setting(store, "reconcile.last", {"at": hours(2), "broken": rng.choice(({}, {"a_send_is_stuck": ["case_1", "fix_2"], "no_verdict": ["case_3"]}))}, "reconcile")
    if some(0.3):
        set_setting(store, "recovery", {"at": hours(20), "made_at": hours(60), "sent_but_no_longer_on_record": rng.choice(([], ["fix_9"], ["fix_8", "fix_9"])), "look_before_approving": some(0.5), "rolled_back": rng.choice(([], ["fix_7"])), "switched_off": rng.choice(([], ["auto_mode"])),
                                        "settings_put_back": rng.choice(([], ["roles"])), "erased_since": rng.choice((0, 2))}, "backup")


def noted(store, incidents: list[dict], seed: int) -> None:
    """People take note of some of them."""
    from core import incidents as core
    rng = random.Random(seed)
    for i in incidents:
        if rng.random() < 0.4 and i["active"]:
            core.acknowledge(store, i, "admin", rng.choice((None, "ops")), rng.choice(("", "looking at it")))
        if rng.random() < 0.3:
            core.add_note(store, i, "admin", "The target was down.")
