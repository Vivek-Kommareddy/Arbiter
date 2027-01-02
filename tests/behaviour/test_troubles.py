"""What an operator is told when something breaks: which records make one incident, how bad it is, whether it still holds and who has it."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from core import approvals, breaker, health, incidents, util
from core.log import set_setting
from tests.behaviour.desk import START, WHO, Board

NO_TARGETS = {"targets": []}


class Desk(Board):
    """Every record is written at a stated minute after nine; the reading is made at `now`."""
    def __init__(self, **flags):
        super().__init__(**flags)
        self.act("intake.run", "", -40 * 24 * 60, turns=3)

    def at(self, minutes):
        return util.iso(START + timedelta(minutes=minutes))

    def act(self, action, subject="", at=0, /, actor="w1", **detail):
        return self.add("activity_log", time=self.at(at), actor=actor, action=action, subject=subject, detail=detail)

    def alert(self, kind, subject="", at=0, message="m", seen=False):
        return self.add("alerts", kind=kind, subject=subject, time=self.at(at), message=message, seen=seen)

    def work(self, subject, at=0, error="TimeoutError", kind="advance", state="dead", **more):
        return self.add("work", kind=kind, subject=subject, state=state, error=error, attempts=3, updated_at=self.at(at), **more)

    def read(self, now=60, days=30, kind=None):
        util.set_now(START + timedelta(minutes=now))
        out = incidents.derive(self.store, self.cfg, days)
        return out if kind is None else [i for i in out if i["kind"] == kind]

    def one(self, kind=None, **kw):
        out = self.read(kind=kind, **kw)
        assert len(out) == 1, [(i["kind"], i["key"]) for i in out]
        return out[0]


@pytest.fixture(autouse=True)
def targets(monkeypatch):
    now = {"targets": []}
    monkeypatch.setattr(health, "snapshot", lambda store, cfg: now)
    return now


def offered(i):
    return {r["name"]: r["available"] for r in i["remedies"]}


def words(i):
    return [e["text"] for e in i["timeline"]]


def test_nothing_is_wrong():
    d = Desk()
    assert d.read() == []
    page = incidents.listing(d.store, d.cfg)
    assert (page["incidents"], page["total"], page["pages"], page["worst"], page["window_days"], page["page_size"]) == ([], 0, 1, None, 30, 25) and page["counts"] == {"open": 0, "acknowledged": 0, "resolved": 0} and page["by_severity"] == {"critical": 0, "major": 0, "minor": 0}


# ---- cases set aside -----------------------------------------------------------------------------------------------
def test_cases_set_aside_for_one_reason_are_one_incident():
    d = Desk()
    for k, at in (("case_1", 5), ("case_2", 9)):
        d.act("work.retry", k, at - 2, attempts=2, error="TimeoutError", retry_in_seconds=60)
        d.act("work.dead", k, at, attempts=3, error="TimeoutError")
        d.work(k, at)
        d.alert("work_dead", k, at)
    d.act("work.dead", "case_3", 20, attempts=3, error="ValueError"), d.work("case_3", 20, "ValueError")
    i, late = sorted(d.read(kind="set_aside"), key=lambda i: i["key"])
    assert late["key"] == "ValueError" and i["key"] == "TimeoutError" and i["id"] != late["id"] and i["id"] == incidents.incident_id("set_aside", "TimeoutError")
    assert (i["severity"], i["status"], i["active"], i["opened_at"], i["first_seen"], i["last_seen"], i["resolved_at"]) == ("major", "open", True, d.at(5), d.at(5), d.at(60), None)
    assert set(i["affected"]["cases"]) == {"case_1", "case_2"} and i["affected"]["case_count"] == 2 and i["title"].startswith("2 cases set aside") and late["title"].startswith("1 case set aside") and i["unseen_alerts"] == 2 and i["signals"] == 4
    assert offered(i) == {"retry_work": True, "alerts_seen": True} and offered(late) == {"retry_work": True} and [t["id"] for t in i["remedies"][0]["targets"]] and i["remedies"][0]["targets"][0]["attempts"] == 3 and "(2 across" in i["remedies"][1]["label"]
    assert words(i)[0] == "Attempt 2 on case case_1 failed (TimeoutError); retry in 60 s." and "Case case_1 was set aside after 3 failed attempts (TimeoutError)." in words(i) and i["timeline_total"] == 6 and i["runbook"] == incidents.RUNBOOK["set_aside"]


@pytest.mark.parametrize("n, severity", [(4, "major"), (5, "critical")])
def test_many_at_once_are_an_outage(n, severity):
    d = Desk()
    for k in range(n):
        d.work(f"case_{k}", 24 * 60 * -k)
    i = d.one()
    assert i["severity"] == severity and (str(n) in i["severity_reason"]) is (n == 5) and i["opened_at"] == d.at(24 * 60 * (1 - n))


@pytest.mark.parametrize("apart, severity", [(15, "critical"), (16, "major")])
def test_what_is_over_was_an_outage_when_it_came_within_an_hour(apart, severity):
    d = Desk()
    for k in range(5):
        d.act("work.dead", f"case_{k}", k * apart, attempts=3, error="E")
        d.act("work.requeued", f"case_{k}", 200 + k, by=WHO)
    i = d.one(now=300)
    assert (i["severity"], i["status"], i["active"], i["resolved_at"], i["last_seen"], i["opened_at"]) == (severity, "resolved", False, d.at(200), d.at(4 * apart), d.at(0)) and offered(i) == {"retry_work": False} and i["remedies"][0]["why_not"] and i["title"].startswith("5 cases")


def test_a_check_of_a_benchmark_question_is_no_case():
    d = Desk()
    for k in ("bench_1", "bench_2"):
        d.act("work.dead", k, 1, attempts=3, error="E"), d.work(k, 1, "E", kind="bench"), d.alert("work_dead", k, 1)
    i = d.one()
    assert i["title"].startswith("2 checks set aside") and i["affected"]["cases"] == [] and all(t["case_id"] is None for t in i["remedies"][0]["targets"])
    d.act("work.dead", "case_1", 2, error="E"), d.work("case_1", 2, "E")
    i = d.one()
    assert i["title"].startswith("1 case and 2 checks") and i["affected"]["cases"] == ["case_1"] and words(i)[-1] == "Case case_1 was set aside after ? failed attempts (E)."


def test_what_is_known_when_little_was_recorded():
    d = Desk()
    d.alert("work_dead", "case_1", 3), d.act("work.requeued", "case_9", 4)
    i = d.one()
    assert i["key"] == "unknown" and not i["active"] and i["affected"]["cases"] == ["case_1"] and i["timeline_total"] == 1, "a case that never failed is not part of it"
    d.work("case_2", 5, error=None), d.work("case_3", 4, error="lease expired")
    out = {i["key"]: i for i in d.read()}
    assert set(out) == {"unknown", "lease expired"} and out["unknown"]["active"] and out["unknown"]["affected"]["cases"] == ["case_2"] and "stopped answering" in out["lease expired"]["cause"] and "stopped answering" not in out["unknown"]["cause"]


# ---- sends ---------------------------------------------------------------------------------------------------------------
def failed(d, ref="error: ConnectionError", at=0, tries=3, state="failed", **more):
    return d.fix(d.case(), state=state, handoff_ref=ref, decided_at=d.at(at), undo={"handoff_tries": tries, **more})


def test_a_fix_that_could_not_be_sent():
    d = Desk(outbound=True)
    f = failed(d, tries=2)
    for n, at in ((1, 3), (2, 8)):
        d.act("fix.handoff_failed", f["fix_id"], at, error="ConnectionError", tries=n)
    i = d.one()
    assert (i["kind"], i["key"], i["severity"], i["opened_at"], i["notes"]) == ("send_failed", "ConnectionError", "major", d.at(8), []) and i["affected"]["fixes"] == [{"fix_id": f["fix_id"], "case_id": f["case_id"], "title": f["title"], "state": "failed", "type": f["type"]}] and i["affected"]["cases"] == [f["case_id"]]
    assert offered(i) == {"retry_handoff": True, "release_held": True} and i["remedies"][0]["targets"] == [{"id": f["fix_id"], "label": f["title"], "case_id": f["case_id"]}] and i["title"].startswith("1 fix ") and words(i) == [f"Sending fix {f['fix_id']} failed (ConnectionError), try {n}." for n in (1, 2)]
    for tries in (0, 3):
        d.store.update("fixes", {"fix_id": f["fix_id"]}, {"undo": {"handoff_tries": tries}})
        assert offered(d.one()) == {"retry_handoff": True, "release_held": False}
    d.cfg = Board().cfg
    assert len(d.one()["notes"]) == 1 and "held" in d.one()["notes"][0], "outbound is off"
    d.cfg = Desk(outbound=True).cfg
    set_setting(d.store, "safe_mode", {"on": True, "reason": "x", "at": d.at(1)}, "pulse")
    assert len(d.read(kind="send_failed")[0]["notes"]) == 1


def test_a_send_that_went_through_later_ends_it():
    d = Desk(outbound=True)
    d.act("fix.handoff_failed", "fix_gone", 3, error="E", tries=3), d.alert("handoff_failed", "fix_gone", 3, seen=True)
    d.act("fix.handoff_retried", "fix_gone", 20), d.act("fix.handed_off", "fix_gone", 21, target="wiki"), d.act("fix.handed_off", "fix_else", 22, target="wiki")
    i = d.one()
    assert (i["status"], i["resolved_at"], i["last_seen"]) == ("resolved", d.at(20), d.at(3)) and i["affected"]["fixes"] == [{"fix_id": "fix_gone", "case_id": None, "title": "(no longer on the board)", "state": "gone", "type": ""}] and i["affected"]["cases"] == [] and offered(i) == {"retry_handoff": False, "release_held": False}
    assert words(i)[-1] == "Fix fix_gone was delivered to wiki." and i["unseen_alerts"] == 0


def test_only_what_still_fails_is_counted():
    """Two sends failed and one went through on the next try: what somebody has to look at is the other."""
    d = Desk(outbound=True)
    stuck, sent = failed(d, "error: E", 1), failed(d, "sent: page 4", 1, state="watching")
    for f in (stuck, sent):
        d.act("fix.handoff_failed", f["fix_id"], 3, error="E", tries=3)
    i = d.one()
    assert i["active"] and [f["fix_id"] for f in i["affected"]["fixes"]] == [stuck["fix_id"]] and i["title"].startswith("1 fix ")


@pytest.mark.parametrize("n, active, severity", [(4, True, "major"), (5, True, "critical"), (4, False, "major"), (5, False, "critical")])
def test_many_sends_failing_together(n, active, severity):
    for ref, action in (("error: E", "fix.handoff_failed"), ("interrupted", "fix.handoff_interrupted")):
        d = Desk(outbound=True)
        for k in range(n):
            f = failed(d, ref, k, state="failed" if active else "handed_off")
            d.act(action, f["fix_id"], k, error="E"), d.act(action, f["fix_id"], 500 + 100 * k, error="E")
        i = d.one(now=2000)
        assert i["severity"] == severity and i["active"] is active and i["affected"]["fix_count"] == n


def test_an_interrupted_send_wants_a_reason():
    d = Desk(outbound=True)
    f = failed(d, "interrupted", at=7)
    d.alert("handoff_interrupted", f["fix_id"], 9)
    i = d.one()
    assert (i["kind"], i["opened_at"], i["first_seen"]) == ("send_interrupted", d.at(9), d.at(7)) and i["remedies"][0]["needs_reason"] and "NOT there" in i["remedies"][0]["confirm"] and not incidents.REMEDIES["retry_handoff"]["needs_reason"] and "have it" in i["title"]


def test_a_send_that_never_finished():
    d = Desk(outbound=True)
    limit = approvals.SENDING_TIMEOUT_MINUTES
    f, g = failed(d, None, 0, state="sending", sending_since=d.at(10)), failed(d, None, 5, state="sending")
    assert d.read(now=5 + limit) == [] and [x["fix_id"] for x in d.one(now=6 + limit)["affected"]["fixes"]] == [g["fix_id"]] and d.one(now=10 + limit)["affected"]["fix_count"] == 1
    i = d.one(now=11 + limit)
    assert i["title"].startswith("2 sends") and (i["severity"], i["opened_at"], i["notes"]) == ("minor", d.at(5), []) and offered(i) == {"release_held": True} and {x["fix_id"] for x in i["affected"]["fixes"]} == {f["fix_id"], g["fix_id"]}
    d.cfg = Board().cfg
    assert "nothing is settled or sent" in d.one(now=11 + limit)["notes"][0]


# ---- agents, the stop switch, safe mode ---------------------------------------------------------------------------------------------
def test_an_agent_that_is_suspended():
    d = Desk()
    d.act("guard.bad_evidence", "case_1", 1, agent="diagnoser", action="dropped"), d.act("guard.bad_evidence", "case_2", 2, agent="diagnoser", action="suspended"), d.act("guard.out_of_charter", "x", 3, agent="verifier", action="dropped")
    d.add("agent_health", agent="diagnoser", state="suspended", reason="bad_evidence", updated_at=d.at(2)), d.add("agent_health", agent="verifier", state="active", reason=None, updated_at=d.at(2))
    d.alert("agent_suspended", "case_2", 2, "FRIDAY suspended the diagnoser agent after 3 strikes")
    i = d.one()
    assert (i["key"], i["severity"], i["opened_at"], i["signals"]) == ("diagnoser", "major", d.at(2), 2) and i["affected"] == {"cases": ["case_1", "case_2"], "case_count": 2, "fixes": [], "fix_count": 0, "agents": ["diagnoser"]} and "bad evidence" in i["cause"] and "is suspended" in i["title"]
    assert words(i)[:2] == ["Guardrail bad evidence on the diagnoser agent; dropped.", "Guardrail bad evidence on the diagnoser agent; FRIDAY suspended the agent."] and offered(i) == {"reinstate_agent": True, "alerts_seen": True} and i["remedies"][0]["targets"] == [{"id": "diagnoser", "label": "diagnoser agent"}]
    d.store.update("agent_health", {"agent": "diagnoser"}, {"state": "active"})
    d.act("agent.reinstated", "diagnoser", 30, actor=WHO, reason="prompt fixed")
    i = d.one()
    assert (i["status"], i["resolved_at"]) == ("resolved", d.at(30)) and "was suspended" in i["title"] and words(i)[-1] == "The diagnoser agent was reinstated: prompt fixed" and not offered(i)["reinstate_agent"]


def test_an_agent_suspended_long_ago_is_dated_from_the_suspension():
    """The row of the agent holds the time of the last reinstatement, and the suspension is older than the days that are read."""
    d = Desk()
    d.add("agent_health", agent="analyst", state="suspended", reason="suspended_by_admin", updated_at=d.at(-200 * 24 * 60))
    for days in (150, 90):
        d.act("agent.suspended", "analyst", -days * 24 * 60, actor=WHO, reason="tests first")
    i = d.one("agent_suspended")
    assert i["active"] and i["opened_at"] == i["first_seen"] == d.at(-90 * 24 * 60)


def test_an_agent_suspended_by_hand_and_an_alert_nobody_can_place():
    d = Desk()
    d.add("agent_health", agent="analyst", state="suspended", reason="suspended_by_admin", updated_at=d.at(4)), d.act("agent.suspended", "analyst", 4, actor=WHO, reason="tests first")
    d.alert("agent_suspended", "", 9, "something else")
    gone, i = sorted(d.read(), key=lambda i: i["active"])
    assert i["cause"].startswith("An admin suspended") and i["opened_at"] == d.at(4) and words(i) == ["The analyst agent was suspended by a person: tests first"] and (gone["key"], gone["active"]) == ("unknown", False)


def test_the_stop_switch():
    d = Desk()
    d.act("stop_switch.on", "", 3, actor=WHO, reason="a wrong page went out")
    f = d.fix(d.case(), state="approved")
    set_setting(d.store, "stop_switch", {"on": True, "by": WHO, "reason": "a wrong page went out", "at": d.at(3)}, WHO)
    i = d.one("stop_switch")
    assert (i["severity"], i["active"], i["opened_at"], i["title"]) == ("critical", True, d.at(3), "The stop switch is on") and i["cause"].startswith(f'{WHO} turned the stop switch on: "a wrong page went out".') and [x["fix_id"] for x in i["affected"]["fixes"]] == [f["fix_id"]] and offered(i) == {"release_stop": True}
    d.act("stop_switch.off", "", 9, actor=WHO), set_setting(d.store, "stop_switch", {"on": False}, WHO)
    i = d.one("stop_switch")
    assert (i["active"], i["resolved_at"], i["affected"]["fix_count"]) == (False, d.at(9), 0) and words(i) == ["The stop switch was turned on: a wrong page went out", "The stop switch was released: no reason recorded"] and offered(i) == {"release_stop": False}


def test_safe_mode():
    d = Desk()
    d.act("setting.changed", "safe_mode", 3, value={"on": True, "reason": "genie_events cannot be read"}), d.act("setting.changed", "roles", 4, value={"on": True})
    set_setting(d.store, "safe_mode", {"on": True, "reason": "genie_events cannot be read", "at": d.at(3)}, "pulse")
    i = d.one("safe_mode")
    assert (i["severity"], i["opened_at"]) == ("critical", d.at(3)) and i["cause"].startswith("Genie_events cannot be read. ") and words(i)[0] == "Safe mode went on: genie_events cannot be read" and offered(i) == {"run_pulse": True}
    d.store.update("settings", {"key": "safe_mode"}, {"value": {"on": False}})
    d.act("setting.changed", "safe_mode", 20, value={"on": False})
    i = d.one("safe_mode")
    assert (i["active"], i["resolved_at"]) == (False, d.at(20)) and words(i)[-1] == "Safe mode ended: no reason recorded" and offered(i) == {"run_pulse": False}
    d.alert("safe_mode", "", 5, "Arbiter went into safe mode")
    i = d.one("safe_mode")
    assert "Arbiter went into safe mode" in words(i) and offered(i) == {"run_pulse": False, "alerts_seen": True}


def test_an_agent_the_log_alone_remembers():
    """Its health row is gone. What was only dropped suspends nobody."""
    d = Desk()
    d.act("guard.bad_evidence", "case_1", 1, agent="tracer", action="dropped")
    assert d.read(kind="agent_suspended") == []
    d.act("guard.bad_evidence", "case_1", 2, agent="tracer", action="suspended")
    i = d.one("agent_suspended")
    assert (i["key"], i["active"], i["affected"]["cases"]) == ("tracer", False, ["case_1"])


# ---- services, records, a backup, evaluation ------------------------------------------------------------------------------------------
def test_a_service_that_does_not_answer():
    d = Desk()
    d.add("breakers", dependency="genie_one", state="open", failures=5, open_until=d.at(90), changed_at=d.at(5), reason="Unavailable")
    d.act("breaker.opened", "genie_one", 5, failures=5), d.act("breaker.opened", "models", 6, failures=5), d.alert("dependency_down", "genie_one", 5)
    d.work("case_1", 6, state="queued", waiting_on="genie_one"), d.work("case_2", 6, state="queued", waiting_on="models"), d.work("case_3", 6, state="queued")
    i = d.one()
    assert (i["key"], i["severity"], i["title"]) == ("genie_one", "minor", "No answer from Genie One") and i["affected"]["cases"] == ["case_1"] and "1 case waits" in i["cause"] and words(i)[0] == "Genie one stopped answering after 5 failed calls in a row."
    d.store.update("breakers", {"dependency": "genie_one"}, {"state": "closed", "failures": 0})
    breaker._of(d.store).read(fresh=True)
    d.act("breaker.closed", "genie_one", 25, minutes=20, released=2)
    i = d.one()
    assert (i["active"], i["resolved_at"], i["affected"]["case_count"]) == (False, d.at(25), 0) and i["title"] == "Genie One did not answer for a while" and words(i)[-1] == "Genie one answers again after 20 minutes; 2 waiting cases released."


def test_records_that_disagree():
    d = Desk()
    set_setting(d.store, "reconcile.last", {"at": d.at(10), "broken": {"two_verdicts": ["case_2", "case_1"], "lost_send": ["fix_1"]}}, "x")
    d.alert("invariant_broken", "two_verdicts", 10), d.act("reconcile.repaired", "open_work", 10, count=2)
    i = d.one()
    assert i["severity"] == "major" and i["affected"]["cases"] == ["case_1", "case_2"] and "2 rules broken" in i["title"] and "lost send (1); two verdicts (2)" in i["cause"] and "The hourly check repaired 2 records: open work." in words(i)
    d.store.update("settings", {"key": "reconcile.last"}, {"value": {"at": d.at(40), "broken": {}}})
    i = d.one()
    assert (i["active"], i["resolved_at"], i["title"]) == (False, d.at(40), "Records did not agree and have been put right")


def test_a_backup_that_was_put_back():
    d = Desk()
    d.act("backup.restored", "", 5, made_at=d.at(-500), check_at_target=["f1"])
    f = d.fix(d.case(), state="check_at_target")
    now = {"at": d.at(5), "made_at": d.at(-500), "sent_but_no_longer_on_record": ["x", "y"], "look_before_approving": True, "rolled_back": ["z"], "switched_off": ["outbound", "auto_mode"], "settings_put_back": ["roles"], "erased_since": 1}
    set_setting(d.store, "recovery", now, "x")
    i = d.one("recovery")
    assert (i["severity"], i["active"], i["opened_at"]) == ("critical", True, d.at(5)) and [x["fix_id"] for x in i["affected"]["fixes"]] == [f["fix_id"]]
    for part in ("1 approved fix may", "look before approving", "2 fixes left after the backup was made and are", "1 fix rolled back since stays", "outbound, auto mode", "check who holds one", "1 erasure made since"):
        assert part in i["cause"]
    assert words(i) == [f"The backup made at {d.at(-500)} was put back. 1 fix to check at the target."]
    d.store.update("settings", {"key": "recovery"}, {"value": {"at": d.at(5), "made_at": d.at(-500), "sent_but_no_longer_on_record": ["x"], "rolled_back": ["z", "w"], "erased_since": 2}})
    cause = d.one("recovery")["cause"]
    assert "1 fix left after the backup was made and is" in cause and "2 fixes rolled back since stay rolled" in cause and "2 erasures" in cause and not any(p in cause for p in ("look before", "Switched off", "Roles"))
    d.act("stop_switch.off", "", 30)
    assert d.one("recovery")["active"], "one fix has not been looked at"
    d.store.update("fixes", {"fix_id": f["fix_id"]}, {"state": "handed_off"})
    i = d.one("recovery")
    assert (i["active"], i["resolved_at"]) == (False, d.at(30)) and i["title"] == "A backup was put back"
    set_setting(d.store, "stop_switch", {"on": True, "at": d.at(31)}, "x")
    assert d.read(kind="recovery")[0]["active"], "stopped: nobody has released it"


def test_an_evaluation_that_got_worse():
    d = Desk()
    d.add("eval_runs", subject="current", passed=True, reasons=[], time=d.at(1)), d.add("eval_runs", subject="what_if", passed=False, reasons=["no"], time=d.at(9))
    d.act("eval.run", "r1", 1, subject="current", passed=True), d.act("eval.run", "r0", 9, subject="what_if", passed=False)
    assert d.read() == []
    d.add("eval_runs", subject="current", passed=False, reasons=["two lost", "one loose"], time=d.at(12)), d.act("eval.run", "r2", 12, subject="current", passed=False, accuracy=0.9, escaped=1, n=20)
    i = d.one()
    assert (i["severity"], i["active"], i["opened_at"]) == ("major", True, d.at(12)) and "two lost; one loose" in i["cause"] and words(i)[-1] == "Evaluation run r2: did not pass, accuracy 0.9, 1 escaped of 20." and offered(i) == {"rerun_evaluation": True} and len(words(i)) == 2
    d.add("eval_runs", subject="current", passed=True, reasons=[], time=d.at(30)), d.act("eval.run", "r3", 30, subject="current", passed=True)
    i = d.one()
    assert (i["active"], i["resolved_at"]) == (False, d.at(30)) and offered(i) == {"rerun_evaluation": False}


# ---- intake ----------------------------------------------------------------------------------------------------------------------------
def scheduled(d, limit=60):
    """The same settings in a workspace, where intake has a schedule."""
    d.cfg = SimpleNamespace(sim=False, get=lambda key, default=None: {"intake_age_minutes": limit} if key == "slo" else BASE(key, default), flag=Board().cfg.flag, threshold=Board().cfg.threshold)
    return d


BASE = Board().cfg.get


def test_intake_that_never_ran():
    d = Board()
    d.__class__ = Desk
    d.act("x", "", -30)
    i = d.one()
    assert (i["severity"], i["active"], i["title"], i["opened_at"]) == ("critical", True, "Intake has never run", d.at(-30)) and offered(i) == {"run_intake": True}


def test_intake_that_reads_nothing():
    d = Desk()
    d.act("intake.skipped", "", 5, skipped="tracing is off"), d.act("intake.skipped", "", 20, skipped="no trace table")
    i = d.one()
    assert (i["severity"], i["opened_at"], i["title"], i["signals"]) == ("critical", d.at(5), "Intake is not reading: no trace table", 2) and words(i)[0] == "Intake read nothing: tracing is off."
    d.act("intake.run", "", 30, turns=4, cases_opened=1), d.act("intake.run", "", 45, turns=1)
    i = d.one()
    assert (i["active"], i["resolved_at"], i["title"]) == (False, d.at(30), "Intake was not reading") and words(i)[-1] == "Intake ran: 4 responses read, 1 cases opened." and offered(i) == {"run_intake": False}
    d.act("intake.skipped", "", 50)
    assert d.one()["opened_at"] == d.at(50) and "no reason recorded" in d.one()["title"]


def test_intake_that_is_late():
    d = scheduled(Desk())
    d.act("intake.run", "", 0, turns=4)
    assert d.read(now=60) == []
    i = d.one(now=62)
    assert (i["severity"], i["opened_at"], i["title"]) == ("major", d.at(60), "Intake last read the sources 62 minutes ago") and d.one(now=240)["severity"] == "major" and d.one(now=241)["severity"] == "critical"
    assert scheduled(d, None).read(now=5000) == []


# ---- targets, auto mode, other alerts -----------------------------------------------------------------------------------------------------
def missed(name, actual=70, limit=60, unit="minutes", ok=False):
    return {"name": name, "actual": actual, "target": limit, "unit": unit, "ok": ok}


def test_a_target_that_is_missed(targets):
    d = Desk()
    targets["targets"] = [missed("Oldest case waiting to be worked"), missed("Time to a verdict, 95th percentile"), missed("Peak responses in one hour, against the design rate"), missed("fine", ok=True), missed("unknown yet", ok=None)]
    d.alert("service_target", "", 3, "Service target missed: Share of investigations held for a person is 40%", seen=True), d.alert("service_target", "", 4, "Service target missed: Oldest case waiting to be worked is 70 minutes")
    out = {i["key"]: i for i in d.read()}
    assert len(out) == 4 and [k for k, i in out.items() if not i["active"]] == ["Share of investigations held for a person"] and [k for k, i in out.items() if i["severity"] == "minor"] == ["Peak responses in one hour, against the design rate"]
    old = out["Oldest case waiting to be worked"]
    assert old["cause"].startswith("It reads 70 against a limit of 60 minutes. The usual cause") and offered(old) == {"run_workers": True, "alerts_seen": True} and old["opened_at"] == d.at(4) and "was missed" in out["Share of investigations held for a person"]["title"] and not out["Share of investigations held for a person"]["cause"].startswith("It reads")


def test_a_target_that_names_an_incident_there_is_already(targets):
    d = Desk()
    name = "Cases set aside after every retry failed"
    targets["targets"] = [missed(name, 1, 0, "cases")]
    d.alert("service_target", "", 3, f"Service target missed: {name} is 1")
    assert d.one()["kind"] == "service_target"
    d.work("case_1", 2)
    i = d.one()
    assert i["kind"] == "set_aside" and i["unseen_alerts"] == 1 and i["timeline_total"] == 1


def test_a_health_reading_that_fails_hides_nothing(monkeypatch):
    d = Desk()
    d.work("case_1", 2)
    monkeypatch.setattr(health, "snapshot", lambda *a: 1 / 0)
    assert d.one()["kind"] == "set_aside"


def test_auto_mode_that_was_taken_back():
    d = Desk()
    types = {"ontology_page": {"mode": "manual", "suspended": {"at": d.at(5), "reason": "an overturned verdict", "subject": "case_7"}}, "rule": {"mode": "auto"}}
    d.cfg = SimpleNamespace(sim=True, get=lambda key, default=None: types if key == "approval.types" else BASE(key, default), flag=Board().cfg.flag, threshold=Board().cfg.threshold)
    d.act("approval.auto_suspended", "ontology_page", 5, reason="an overturned verdict", subject="case_7"), d.alert("auto_suspended", "case_7", 5, "Auto mode for ontology page returned to manual: x"), d.act("approval.auto_suspended", "join_rule", 2, subject="case_8"), d.act("approval.mode_set", "join_rule", 3, mode="manual"), d.act("approval.mode_set", "join_rule", 9, mode="auto")
    on, was = d.read()
    assert (on["key"], on["severity"], on["opened_at"], on["affected"]["cases"], on["signals"]) == ("ontology_page", "minor", d.at(5), ["case_7"], 2) and on["cause"].startswith("An overturned verdict. ") and (was["key"], was["status"], was["resolved_at"], was["affected"]["cases"]) == ("join_rule", "resolved", d.at(9), ["case_8"])
    assert words(was) == ["Auto mode for join rule returned to manual: no reason recorded", "Approval mode for join rule was set to manual.", "Approval mode for join rule was set to auto."]


def test_other_alerts_are_open_until_they_are_read():
    d = Desk()
    d.alert("planted_missed", "case_1", 1), d.alert("trust_drop", "orders", 2), d.alert("trust_drop", "orders", 3, seen=True)
    major, minor = d.read()
    assert (major["key"], major["severity"], major["affected"]["cases"]) == ("planted_missed", "major", ["case_1"]) and (minor["key"], minor["severity"], minor["affected"]["cases"], minor["unseen_alerts"], minor["signals"]) == ("trust_drop", "minor", [], 1, 2) and minor["title"] == "Trust drop: 1 unread alert" and "(2 across" in minor["remedies"][0]["label"]
    d.store.update("alerts", {"seen": False}, {"seen": True})
    d.act("alerts.seen", "", 10, actor=WHO, count=2)
    out = {i["key"]: i for i in d.read()}
    assert out["trust_drop"]["title"] == "Trust drop: 2 alerts, all read" and out["trust_drop"]["resolved_at"] == d.at(10) and out["trust_drop"]["remedies"] == [] and words(out["trust_drop"])[-1] == f"{WHO} marked 2 alerts as seen."


def test_how_far_back_it_looks():
    d = Desk()
    old = -31 * 24 * 60
    d.alert("trust_drop", "a", old, seen=True)
    assert d.read(now=0) == [] and len(d.read(now=0, days=32)) == 1 and len(d.read(now=0, days=1000)) == 1 and d.read(now=0, days=0) == [] and d.read(now=0, days=-5) == []
    d.alert("trust_drop", "a", old)
    assert len(d.read(now=0)) == 1, "an unread alert counts however old it is"
    far = Desk()
    far.alert("trust_drop", "a", -91 * 24 * 60, seen=True)
    assert far.read(now=0, days=1000) == [] and incidents.listing(far.store, far.cfg, days=1000)["window_days"] == 90 and incidents.listing(far.store, far.cfg, days=-4)["window_days"] == 1


# ---- who has it ----------------------------------------------------------------------------------------------------------------------------
def test_who_takes_an_incident():
    d = Desk()
    d.work("case_1", 2)
    i = d.one(now=10)
    with pytest.raises(incidents.IncidentError):
        incidents.acknowledge(d.store, i, "")
    incidents.acknowledge(d.store, i, WHO, note="  looking \n at it ")
    i = d.one(now=12)
    assert (i["status"], i["owner"], i["acknowledged_by"], i["acknowledged_at"]) == ("acknowledged", WHO, WHO, d.at(10)) and words(i) == [f"Acknowledged, owner {WHO}: looking at it"]
    for kw in ({}, {"note": "  "}, {"owner": WHO}):
        with pytest.raises(incidents.IncidentError):
            incidents.acknowledge(d.store, i, WHO, **kw)
    incidents.acknowledge(d.store, i, "lead", owner="ops"), incidents.add_note(d.store, i, "lead", "abc"), incidents.record_remedy(d.store, i, "lead", i["remedies"][0], ["w"], "warehouse is back", {"done": 2, "failed": ["x"]})
    i = d.one(now=14)
    assert (i["owner"], i["acknowledged_by"], i["status"]) == ("ops", WHO, "acknowledged") and sorted(words(i))[1:] == ["Assigned to ops.", 'Remedy "Retry" carried out (2 done, 1 refused): warehouse is back', "abc"]
    with pytest.raises(incidents.IncidentError):
        incidents.add_note(d.store, i, "lead", " ab ")
    d.store.update("work", {"subject": "case_1"}, {"state": "done"})
    d.act("work.dead", "case_1", 2, error="TimeoutError")
    i = d.one(now=16)
    assert (i["status"], i["owner"], i["acknowledged_by"]) == ("resolved", None, None)
    with pytest.raises(incidents.IncidentError):
        incidents.acknowledge(d.store, i, "lead")


def test_taking_it_does_not_last_into_the_next_time():
    d = Desk()
    d.work("case_1", 2), incidents.acknowledge(d.store, d.one(now=10), WHO)
    d.store.update("work", {"subject": "case_1"}, {"updated_at": d.at(20)})
    i = d.one(now=30)
    assert (i["status"], i["owner"], i["opened_at"]) == ("open", None, d.at(20)) and i["timeline_total"] == 1
    other = Desk()
    f = failed(other, at=1)
    other.act("fix.handoff_failed", f["fix_id"], 1, error="ConnectionError"), incidents.acknowledge(other.store, other.one(now=10), WHO)
    assert other.one(now=11)["status"] == "acknowledged"


def test_the_list():
    d = Desk()
    d.work("case_1", 2, "A"), d.work("case_2", 3, "B"), d.alert("trust_drop", "a", 4), d.alert("trust_rise", "a", 1, seen=True), d.act("stop_switch.on", "", 5), set_setting(d.store, "stop_switch", {"on": True, "at": d.at(5)}, WHO)
    incidents.acknowledge(d.store, [i for i in d.read(now=10) if i["key"] == "A"][0], WHO)
    page = incidents.listing(d.store, d.cfg)
    rows = page["incidents"]
    assert [(r["status"], r["severity"]) for r in rows] == [("open", "critical"), ("open", "major"), ("open", "minor"), ("acknowledged", "major"), ("resolved", "minor")] and page["counts"] == {"open": 3, "acknowledged": 1, "resolved": 1} and page["by_severity"] == {"critical": 1, "major": 2, "minor": 1} and page["worst"] == "critical"
    assert (rows[1]["cases"], rows[1]["fixes"], rows[1]["agents"], rows[1]["remedies"]) == (1, 0, [], ["Retry"]) and "timeline" not in rows[1] and rows[4]["remedies"] == []
    count = lambda **kw: incidents.listing(d.store, d.cfg, **kw)["total"]  # noqa: E731
    assert [count(status="active"), count(status="resolved"), count(status="open,resolved"), count(severity="major"), count(status="open", severity="major,minor"), count(status="active,resolved")] == [4, 1, 4, 2, 2, 5]
    two = incidents.listing(d.store, d.cfg, page=2, page_size=2)
    assert [r["id"] for r in two["incidents"]] == [r["id"] for r in rows[2:4]] and (two["pages"], two["total"], two["page"]) == (3, 5, 2) and incidents.listing(d.store, d.cfg, page=0, page_size=0)["page_size"] == 1 and incidents.listing(d.store, d.cfg, page_size=900)["page_size"] == 100 and incidents.listing(d.store, d.cfg, page=0)["page"] == 1 and len(incidents.listing(d.store, d.cfg, page=3, page_size=2)["incidents"]) == 1
    for bad in ({"status": "closed"}, {"severity": "bad"}):
        with pytest.raises(incidents.IncidentError):
            count(**bad)
    assert incidents.get(d.store, d.cfg, rows[1]["id"])["title"] == rows[1]["title"] and incidents.get(d.store, d.cfg, "inc-none") is None
