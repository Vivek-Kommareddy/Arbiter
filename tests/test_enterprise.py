"""Incidents, the audit trail and search. Invented data only.

Every incident here is produced the way a real one is: by failing work through the queue, failing a send through
the approval desk, striking an agent through FRIDAY, and so on. The two exceptions are marked where they occur.
"""
import csv
import io
import json
import time

import pytest

from conftest import World
from core import approvals, controls, health, incidents, privacy, queue, util
from core.log import activity

ADMIN = "ops.admin@example.invalid"
REASON = "Checked the cause and it is dealt with."


class Down:
    """The simulated platform with its outbound connector failing."""

    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        return getattr(self._real, name)

    def send(self, fix, case):
        raise ConnectionError("the target does not answer")


def set_aside(w, case_id, error="TimeoutError"):
    """Fail a case's last allowed attempt through the queue, so it is set aside as a worker would set it aside."""
    wid = queue.enqueue(w.store, "advance", case_id) or queue.work_id("advance", case_id)
    item = queue.claim_one(w.store, w.cfg, "worker-test", wid)
    assert item, "the work item could not be claimed"
    item["attempts"] = int(w.cfg.get("queue.max_attempts", 4))
    assert queue.fail(w.store, w.cfg, item, error, time.time()) == "dead"
    return wid


def waiting_fix(w, index=0):
    return [f for f in w.store.select("fixes", {"state": "awaiting_approval"}, order="created_at asc") if f["type"] != "recall_notice"][index]["fix_id"]


def fail_send(w, fix_id=None, tries=approvals.MAX_HANDOFF_TRIES):
    """Approve a fix while its target is down. Arbiter tries `tries` times."""
    fix_id = fix_id or waiting_fix(w)
    down = Down(w.platform)
    approvals.decide(w.store, w.base, down, fix_id, "approver@example.invalid", "approved", "Proof reviewed and the draft is correct.")
    for _ in range(tries - 1):
        approvals.release_held(w.store, w.base, down)
    assert w.store.get("fixes", fix_id)["state"] == "failed"
    return fix_id


def suspend_by_friday(w, agent="verifier"):
    from agents.friday import agent as friday
    case = w.store.select("cases", limit=1)[0]["case_id"]
    for _ in range(int(friday.CHARTERS.get("strikes_to_suspend", 3))):
        friday.strike(w.store, case, agent, "out_of_charter_claim", "finding_removed", {"claim": "answer_incorrect"})
    assert friday.health(w.store, agent)["state"] == "suspended"
    return case


def of(w, kind, key=None):
    rows = [i for i in incidents.derive(w.store, w.cfg) if i["kind"] == kind and (key is None or i["key"] == key)]
    return rows[0] if rows else None


def actions(store, subject=None, actor=None):
    where = {k: v for k, v in (("subject", subject), ("actor", actor)) if v is not None}
    return [a["action"] for a in store.select("activity_log", where or None, order="time asc")]


@pytest.fixture()
def world():
    """How many of these cases wait for a person turns on the luck of the simulated reruns, and lies close to the service target.
    Whether it is missed is an incident of its own, and not what these tests are about."""
    w = World(reruns=True, outbound=True, investigate=True)
    w.base.data["slo"]["held_for_person_share_max"] = 1.0
    return w


# ---- deriving incidents, and their resolution ------------------------------------------------------------------------
def test_a_healthy_board_has_no_incident(world):
    assert incidents.derive(world.store, world.cfg) == []
    page = incidents.listing(world.store, world.cfg)
    assert page["total"] == 0 and page["worst"] is None and page["counts"] == {"open": 0, "acknowledged": 0, "resolved": 0}


def test_cases_set_aside_with_one_error_are_one_incident_and_it_resolves_when_they_are_retried(world):
    cases = [c["case_id"] for c in world.store.select("cases", limit=7)]
    work = [set_aside(world, c) for c in cases[:2]]
    set_aside(world, cases[2], "KeyError")
    mine = [i for i in incidents.derive(world.store, world.cfg) if i["kind"] == "set_aside"]
    assert len(mine) == 2                                    # grouped by the kind of error, not one per alert
    inc = of(world, "set_aside", "TimeoutError")
    assert inc["id"] == incidents.incident_id("set_aside", "TimeoutError")           # stable, derived
    assert inc["status"] == "open" and inc["severity"] == "major" and inc["active"]
    assert sorted(inc["affected"]["cases"]) == sorted(cases[:2]) and inc["affected"]["case_count"] == 2
    said = [e["action"] for e in inc["timeline"]]
    assert said.count("work.dead") == 2 and said.count("alert.work_dead") == 2
    assert [e["time"] for e in inc["timeline"]] == sorted(e["time"] for e in inc["timeline"])      # in order
    retry = inc["remedies"][0]
    assert retry["name"] == "retry_work" and retry["available"] and retry["roles"] == ["admin"] and sorted(t["id"] for t in retry["targets"]) == sorted(work)
    assert "TimeoutError" in inc["cause"] and inc["runbook"]["section"] == "A case was set aside" and inc["first_seen"] <= inc["last_seen"]

    for c in cases[3:6]:                                     # five with one cause reads as an outage
        set_aside(world, c)
    assert of(world, "set_aside", "TimeoutError")["severity"] == "critical"

    for w in world.store.select("work", {"state": "dead", "error": "TimeoutError"}):
        queue.retry(world.store, w["work_id"], ADMIN)
    after = of(world, "set_aside", "TimeoutError")
    assert after["id"] == inc["id"] and after["status"] == "resolved" and not after["active"] and after["resolved_at"]
    assert "work.requeued" in [e["action"] for e in after["timeline"]] and not after["remedies"][0]["available"]
    assert after["severity"] == "critical"                   # five failed together: it was an outage, and the record keeps saying so
    assert of(world, "set_aside", "KeyError")["status"] == "open"       # the other problem is still there


def test_a_failed_send_is_an_incident_until_the_fix_is_sent(world):
    fix = fail_send(world)
    inc = of(world, "send_failed", "ConnectionError")
    assert inc["status"] == "open" and inc["severity"] == "major"
    assert [f["fix_id"] for f in inc["affected"]["fixes"]] == [fix] and inc["affected"]["cases"] == [world.store.get("fixes", fix)["case_id"]]
    said = [e["action"] for e in inc["timeline"]]
    assert said.count("fix.handoff_failed") == approvals.MAX_HANDOFF_TRIES and "alert.handoff_failed" in said
    by = {r["name"]: r for r in inc["remedies"]}
    assert by["retry_handoff"]["available"] and by["retry_handoff"]["roles"] == ["approver", "admin"]
    assert not by["release_held"]["available"]               # no tries left: Arbiter will not try again by itself
    approvals.retry_handoff(world.store, world.cfg, world.platform, fix, "approver@example.invalid")
    after = of(world, "send_failed", "ConnectionError")
    assert after["status"] == "resolved" and after["resolved_at"] and after["affected"]["fixes"][0]["state"] in approvals.DONE


def test_a_send_that_never_finished_is_settled_and_then_needs_a_person(world):
    fix = waiting_fix(world)
    world.flags(outbound=False)
    approvals.decide(world.store, world.base, world.platform, fix, "approver@example.invalid", "approved", "Proof reviewed and the draft is correct.")
    world.flags(outbound=True)
    # A worker claimed the send and died: the row is left exactly as `handoff` leaves it before the connector is called.
    world.store.update("fixes", {"fix_id": fix}, {"state": "sending", "handoff_ref": "send_dead", "undo": {"sending_since": util.ago(minutes=40)}})
    stuck = of(world, "send_stuck")
    assert stuck["status"] == "open" and stuck["severity"] == "minor" and stuck["remedies"][0]["name"] == "release_held"
    approvals.release_held(world.store, world.base, world.platform)
    assert of(world, "send_stuck") is None
    inc = of(world, "send_interrupted")
    assert inc["status"] == "open" and inc["severity"] == "major" and [f["fix_id"] for f in inc["affected"]["fixes"]] == [fix]
    again = inc["remedies"][0]
    assert again["name"] == "retry_handoff" and again["needs_reason"] and "NOT there" in again["confirm"]     # it could deliver twice


def test_a_suspended_agent_is_an_incident_until_it_is_reinstated(world):
    from agents.friday import agent as friday
    case = suspend_by_friday(world, "verifier")
    inc = of(world, "agent_suspended", "verifier")
    assert inc["status"] == "open" and inc["severity"] == "major" and inc["affected"]["agents"] == ["verifier"] and case in inc["affected"]["cases"]
    assert "out of charter claim" in inc["cause"]
    assert [e["source"] for e in inc["timeline"]].count("guard") == 3 and "alert.agent_suspended" in [e["action"] for e in inc["timeline"]]
    assert inc["remedies"][0]["name"] == "reinstate_agent" and inc["remedies"][0]["needs_reason"]
    friday.reinstate(world.store, "verifier", ADMIN, REASON)
    after = of(world, "agent_suspended", "verifier")
    assert after["status"] == "resolved" and after["resolved_at"] and after["title"].endswith("was suspended")
    friday.suspend(world.store, "hunter", ADMIN, "Suspended by hand while its prompt is fixed.")
    assert "by hand" in of(world, "agent_suspended", "hunter")["cause"]


def test_the_stop_switch_and_safe_mode_are_critical_incidents(world):
    controls.set_stop(world.store, True, ADMIN, "Wrong notices are going out.")
    fix = waiting_fix(world)
    approvals.decide(world.store, world.base, world.platform, fix, "approver@example.invalid", "approved", "Proof reviewed and the draft is correct.")
    inc = of(world, "stop_switch")
    assert inc["severity"] == "critical" and inc["status"] == "open" and "Wrong notices" in privacy.with_notes(world.store, inc["cause"])
    assert fix in [f["fix_id"] for f in inc["affected"]["fixes"]]         # approved and held
    assert incidents.listing(world.store, world.cfg)["worst"] == "critical"
    controls.set_stop(world.store, False, ADMIN, REASON)
    assert of(world, "stop_switch")["status"] == "resolved"

    world.store.update("settings", {"key": "sources"}, {"value": {}})     # the trace table is gone: the pulse finds it
    from core import living
    living.pulse(world.store, world.base, world.platform)
    safe = of(world, "safe_mode")
    assert safe and safe["severity"] == "critical" and safe["status"] == "open" and "source.traces" in safe["cause"]
    assert safe["remedies"][0]["name"] == "run_pulse"


def test_a_failed_evaluation_is_an_incident_until_a_run_passes(world):
    from core import evals
    # Written as `evals.run` and `evals.nightly` write a failed night: a run row, its log entry and the alert.
    run = {"run_id": util.new_id("evl"), "label": "Nightly check of the current rules", "subject": "current", "candidate": {}, "metrics": {"accuracy": 0.7, "escaped": 3, "n": 40},
           "baseline": None, "passed": False, "reasons": ["escaped errors rise from 0 to 3"], "by": "evals", "time": util.iso()}
    world.store.insert("eval_runs", run)
    activity(world.store, "evals", "eval.run", run["run_id"], {"subject": "current", "passed": False, "accuracy": 0.7, "escaped": 3, "n": 40})
    approvals.alert(world.store, "eval_regression", "The nightly evaluation did not pass: escaped errors rise from 0 to 3.", run["run_id"])
    inc = of(world, "eval_regression")
    assert inc["status"] == "open" and inc["severity"] == "major" and "escaped errors rise" in inc["cause"]
    time.sleep(0.01)
    world.investigate()
    evals.freeze(world.store, world.cfg)            # a run over no labelled case judges nothing, so it closes nothing either
    assert evals.run(world.store, world.cfg, "Run from the app", "current", by=ADMIN)["passed"]
    after = of(world, "eval_regression")
    assert after["status"] == "resolved" and after["resolved_at"]


def test_intake_that_reads_nothing_is_an_incident_until_it_runs(world):
    from intake import pipeline as intake
    world.flags(genie_one_tracing=False)
    time.sleep(0.01)
    assert intake.run(world.store, world.base)["skipped"]
    inc = of(world, "intake")
    assert inc["status"] == "open" and inc["severity"] == "critical" and "tracing flag is off" in inc["title"]
    assert inc["remedies"][0]["name"] == "run_intake"
    world.flags(genie_one_tracing=True)
    time.sleep(0.01)
    intake.run(world.store, world.base)
    after = of(world, "intake")
    assert after["status"] == "resolved" and after["resolved_at"]


def test_a_missed_service_target_is_an_incident_and_set_aside_does_not_get_two(world):
    case = world.store.select("cases", {"state": "review"}, limit=1)[0]
    wid = queue.enqueue(world.store, "advance", case["case_id"])
    world.store.update("cases", {"case_id": case["case_id"]}, {"updated_at": util.ago(hours=2)})      # it has waited two hours
    set_aside(world, world.store.select("cases", {"state": "prove"}, limit=1)[0]["case_id"])
    assert sorted(health.check(world.store, world.cfg)["breached"]) == ["Cases set aside after every retry failed", "Oldest case waiting to be worked"]
    targets = [i for i in incidents.derive(world.store, world.cfg) if i["kind"] == "service_target"]
    assert [i["key"] for i in targets] == ["Oldest case waiting to be worked"]       # the set-aside target joined the set-aside incident
    assert targets[0]["severity"] == "major" and targets[0]["status"] == "open" and "120" in targets[0]["cause"]
    assert targets[0]["remedies"][0]["name"] == "run_workers"
    assert "alert.service_target" in [e["action"] for e in of(world, "set_aside")["timeline"]]
    case = world.store.get("cases", case["case_id"])
    item = queue.claim_one(world.store, world.cfg, "worker-test", wid)
    queue.complete(world.store, item, "parked", f"{case['state']}@{case['updated_at']}", time.time(), 0)
    assert [i["status"] for i in incidents.derive(world.store, world.cfg) if i["kind"] == "service_target"] == ["resolved"]


def test_an_unread_alert_of_any_other_kind_is_a_minor_incident_until_it_is_seen(world):
    approvals.alert(world.store, "trust_drop", "Trust in gold.claims fell by 0.21", "gold.claims")
    approvals.alert(world.store, "planted_missed", "A planted bad case was not caught.", "case_x")
    assert of(world, "alert", "trust_drop")["severity"] == "minor" and of(world, "alert", "planted_missed")["severity"] == "major"
    inc = of(world, "alert", "trust_drop")
    assert inc["status"] == "open" and inc["remedies"][0]["name"] == "alerts_seen" and "2 across Arbiter" in inc["remedies"][0]["label"]
    approvals.alerts_seen(world.store, ADMIN)
    assert of(world, "alert", "trust_drop")["status"] == "resolved"


def test_acknowledging_assigning_and_notes_are_log_entries_and_do_not_outlive_the_incident(world):
    case = world.store.select("cases", limit=1)[0]["case_id"]
    wid = set_aside(world, case)
    inc = of(world, "set_aside")
    incidents.acknowledge(world.store, inc, ADMIN, note="Warehouse was restarting; watching it.")
    incidents.add_note(world.store, inc, ADMIN, "Warehouse is back at 14:05.")
    inc = of(world, "set_aside")
    assert inc["status"] == "acknowledged" and inc["owner"] == ADMIN and inc["acknowledged_by"] == ADMIN
    incidents.acknowledge(world.store, inc, ADMIN, owner="oncall@example.invalid")
    inc = of(world, "set_aside")
    assert inc["owner"] == "oncall@example.invalid" and inc["status"] == "acknowledged"
    assert [e["action"] for e in inc["timeline"] if e["source"] == "person"] == ["incident.acknowledged", "incident.note", "incident.assigned"]
    assert actions(world.store, subject=inc["id"]) == ["incident.acknowledged", "incident.note", "incident.assigned"]
    with pytest.raises(incidents.IncidentError):
        incidents.add_note(world.store, inc, ADMIN, " ")
    queue.retry(world.store, wid, ADMIN)
    done = of(world, "set_aside")
    assert done["status"] == "resolved" and done["owner"] is None
    with pytest.raises(incidents.IncidentError):
        incidents.acknowledge(world.store, done, ADMIN)                  # nobody takes an incident that no longer holds
    time.sleep(0.01)
    set_aside(world, case)
    again = of(world, "set_aside")
    assert again["id"] == inc["id"] and again["status"] == "open" and again["owner"] is None        # the same problem came back: it needs taking again


def test_the_list_is_paged_filtered_and_puts_what_still_holds_first(world):
    cases = [c["case_id"] for c in world.store.select("cases", limit=3)]
    wid = set_aside(world, cases[0], "KeyError")
    queue.retry(world.store, wid, ADMIN)                                 # resolved
    set_aside(world, cases[1])                                           # major, open
    controls.set_stop(world.store, True, ADMIN, "Stopping to look at it.")     # critical, open
    approvals.alert(world.store, "trust_drop", "Trust in gold.claims fell by 0.21", "gold.claims")      # minor, open
    page = incidents.listing(world.store, world.cfg)
    assert [(i["severity"], i["status"]) for i in page["incidents"]] == [("critical", "open"), ("major", "open"), ("minor", "open"), ("major", "resolved")]
    assert page["counts"] == {"open": 3, "acknowledged": 0, "resolved": 1} and page["by_severity"] == {"critical": 1, "major": 1, "minor": 1}
    assert [i["status"] for i in incidents.listing(world.store, world.cfg, status="resolved")["incidents"]] == ["resolved"]
    assert [i["severity"] for i in incidents.listing(world.store, world.cfg, status="active", severity="critical,minor")["incidents"]] == ["critical", "minor"]
    two = incidents.listing(world.store, world.cfg, page=2, page_size=3)
    assert two["pages"] == 2 and len(two["incidents"]) == 1 and two["total"] == 4
    assert "timeline" not in page["incidents"][0]
    with pytest.raises(incidents.IncidentError):
        incidents.listing(world.store, world.cfg, status="closed")


# ---- the API ----------------------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def app():
    """The app on a world of its own, so nothing here depends on, or disturbs, the demo data other tests use."""
    from fastapi.testclient import TestClient
    from app.backend import enterprise, main
    w = World(reruns=True, outbound=True, investigate=True)
    before = main.STORE
    main.STORE = w.store
    enterprise._incident_cache.clear()
    try:
        yield TestClient(main.app), w, main
    finally:
        main.STORE = before


@pytest.fixture()
def api(app):
    from app.backend import enterprise
    enterprise._incident_cache.clear()
    return app


def as_(role, email=None):
    return {"X-Arbiter-Dev-Role": role, **({"X-Arbiter-Dev-User": email} if email else {})}


def remedy(client, inc, name, role="admin", email=ADMIN, **body):
    return client.post(f"/api/incidents/{inc['id']}/remedy/{name}", headers=as_(role, email), json=body)


def test_someone_with_no_role_reaches_none_of_it(api):
    client, w, _ = api
    set_aside(w, w.store.select("cases", limit=1)[0]["case_id"], "NoRoleError")
    inc = of(w, "set_aside", "NoRoleError")
    for path in ("/incidents", f"/incidents/{inc['id']}", "/audit", "/audit/export", "/audit/entry/x"):
        assert client.get("/api" + path, headers=as_("none")).status_code == 403, path
    for path, body in ((f"/incidents/{inc['id']}/ack", {}), (f"/incidents/{inc['id']}/note", {"note": "hello there"}), (f"/incidents/{inc['id']}/remedy/retry_work", {})):
        assert client.post("/api" + path, headers=as_("none"), json=body).status_code == 403, path
    assert of(w, "set_aside", "NoRoleError")["status"] == "open" and actions(w.store, subject=inc["id"]) == []


def test_staff_read_incidents_and_only_admins_take_them(api):
    client, w, _ = api
    inc = of(w, "set_aside", "NoRoleError") or (set_aside(w, w.store.select("cases", limit=1)[0]["case_id"], "NoRoleError"), of(w, "set_aside", "NoRoleError"))[1]
    for role in ("reviewer", "approver", "governance", "admin"):
        page = client.get("/api/incidents", headers=as_(role))
        assert page.status_code == 200 and inc["id"] in [i["id"] for i in page.json()["incidents"]]
        assert page.json()["can"]["acknowledge"] is (role == "admin")
    assert client.get("/api/incidents?status=nonsense", headers=as_("admin")).status_code == 400
    assert client.get("/api/incidents?status=resolved&severity=minor", headers=as_("admin")).status_code == 200
    assert client.get("/api/incidents/inc-nothing", headers=as_("admin")).status_code == 404
    one = client.get(f"/api/incidents/{inc['id']}", headers=as_("reviewer")).json()
    assert one["timeline"] and one["remedies"][0]["allowed"] is False and one["cause"] and one["runbook"]["steps"]
    for role in ("reviewer", "approver", "governance"):
        assert client.post(f"/api/incidents/{inc['id']}/ack", headers=as_(role), json={}).status_code == 403
        assert client.post(f"/api/incidents/{inc['id']}/note", headers=as_(role), json={"note": "a note"}).status_code == 403
    took = client.post(f"/api/incidents/{inc['id']}/ack", headers=as_("admin", ADMIN), json={"note": "Looking at the warehouse."})
    assert took.status_code == 200 and took.json()["status"] == "acknowledged" and took.json()["owner"] == ADMIN
    assert client.post(f"/api/incidents/{inc['id']}/ack", headers=as_("admin", ADMIN), json={}).status_code == 409         # already theirs
    gave = client.post(f"/api/incidents/{inc['id']}/ack", headers=as_("admin", ADMIN), json={"owner": "oncall@example.invalid"})
    assert gave.json()["owner"] == "oncall@example.invalid"
    assert client.post(f"/api/incidents/{inc['id']}/note", headers=as_("admin", ADMIN), json={"note": ""}).status_code == 400
    noted = client.post(f"/api/incidents/{inc['id']}/note", headers=as_("admin", ADMIN), json={"note": "Warehouse is back."})
    assert noted.status_code == 200 and "Warehouse is back." in [e["text"] for e in noted.json()["timeline"]]
    assert actions(w.store, subject=inc["id"], actor=ADMIN) == ["incident.acknowledged", "incident.assigned", "incident.note"]


def test_retrying_set_aside_work_needs_an_admin_and_is_logged(api):
    client, w, _ = api
    cases = [c["case_id"] for c in w.store.select("cases", limit=3)]
    work = [set_aside(w, c, "RetryError") for c in cases[1:3]]
    inc = of(w, "set_aside", "RetryError")
    for role in ("reviewer", "approver", "governance"):
        assert remedy(client, inc, "retry_work", role).status_code == 403
    assert w.store.count("work", {"state": "dead", "error": "RetryError"}) == 2
    assert remedy(client, inc, "no_such_remedy").status_code == 404
    assert remedy(client, inc, "reinstate_agent", reason=REASON).status_code == 404        # not a remedy of this incident
    assert remedy(client, inc, "retry_work", target="advance:case_of_another_incident").status_code == 400
    one = remedy(client, inc, "retry_work", target=work[0])
    assert one.status_code == 200 and one.json()["status"] == "open" and w.store.get("work", work[0])["state"] == "queued"
    rest = remedy(client, inc, "retry_work", reason="Warehouse is back.")       # no target: everything the incident lists
    assert rest.status_code == 200 and rest.json()["status"] == "resolved" and w.store.count("work", {"state": "dead", "error": "RetryError"}) == 0
    assert actions(w.store, actor=ADMIN).count("work.requeued") == 2          # the existing function wrote its own entry
    logged = [a for a in w.store.select("activity_log", {"action": "incident.remedy", "subject": inc["id"]}, order="time asc")]
    assert [a["actor"] for a in logged] == [ADMIN, ADMIN] and logged[0]["detail"]["targets"] == [work[0]] and logged[0]["detail"]["calls"] == "core.queue.retry"
    assert privacy.with_notes(w.store, logged[1]["detail"]["reason"]) == "Warehouse is back." and logged[1]["detail"]["outcome"] == {"done": 1, "failed": []}
    assert remedy(client, inc, "retry_work").status_code == 409              # resolved: nothing to do


def test_an_approver_sends_a_failed_fix_again_and_the_switches_still_hold(api):
    client, w, main = api
    fix = fail_send(w)
    inc = of(w, "send_failed", "ConnectionError")
    assert remedy(client, inc, "retry_handoff", "reviewer").status_code == 403
    assert remedy(client, inc, "release_held", "approver").status_code == 403           # that one is an admin's
    assert remedy(client, inc, "release_held").status_code == 409                       # no tries left
    controls.set_stop(w.store, True, ADMIN, "Stopping to look at it.")
    held = remedy(client, inc, "retry_handoff", "approver", "approver@example.invalid", target=fix)
    assert held.status_code == 200 and w.store.get("fixes", fix)["state"] == "approved"          # held, not sent: the remedy is not a way round the stop switch
    assert held.json()["done"][0]["result"] == {"state": "approved"}
    stop = of(w, "stop_switch")
    assert remedy(client, stop, "release_stop", "approver", reason=REASON).status_code == 403
    assert remedy(client, stop, "release_stop").status_code == 400                                # an admin, and still a reason
    assert controls.stopped(w.store)
    released = remedy(client, stop, "release_stop", reason=REASON)
    assert released.status_code == 200 and controls.stopped(w.store)                               # asked for: a second admin releases it
    asked = released.json()["done"][0]["result"]["request_id"]
    second = client.post(f"/api/changes/{asked}/decide", headers=as_("admin", "second.admin@example.invalid"), json={"decision": "approved", "reason": REASON})
    assert second.status_code == 200 and of(w, "stop_switch")["status"] == "resolved" and not controls.stopped(w.store)
    assert w.store.get("fixes", fix)["state"] in approvals.DONE               # releasing sends what was held, as the Operations switch does
    assert "stop_switch.off" in actions(w.store, actor="second.admin@example.invalid") and "fix.handoff_retried" in actions(w.store, actor="approver@example.invalid")
    assert [a["detail"]["remedy"] for a in w.store.select("activity_log", {"action": "incident.remedy", "subject": stop["id"]})] == ["release_stop"]
    assert of(w, "send_failed", "ConnectionError")["status"] == "resolved"


def test_an_admin_sends_what_is_waiting_but_nothing_leaves_while_outbound_is_off(api):
    client, w, _ = api
    fix = fail_send(w, tries=1)                                # one failed try: Arbiter may try again by itself
    inc = of(w, "send_failed", "ConnectionError")
    assert {r["name"]: r["available"] for r in inc["remedies"]}["release_held"] is True
    w.flags(outbound=False)
    assert any("Outbound actions are switched off" in n for n in of(w, "send_failed", "ConnectionError")["notes"])
    off = remedy(client, inc, "release_held")
    assert off.status_code == 200 and off.json()["done"][0]["result"] == {"sent": 0} and w.store.get("fixes", fix)["state"] == "failed"
    w.flags(outbound=True)
    on = remedy(client, inc, "release_held")
    assert on.status_code == 200 and on.json()["done"][0]["result"]["sent"] >= 1 and w.store.get("fixes", fix)["state"] in approvals.DONE
    assert on.json()["status"] == "resolved"


def test_an_interrupted_send_is_sent_again_only_with_a_reason(api):
    client, w, _ = api
    fix = waiting_fix(w)
    w.flags(outbound=False)
    approvals.decide(w.store, w.base, w.platform, fix, "approver@example.invalid", "approved", "Proof reviewed and the draft is correct.")
    w.flags(outbound=True)
    w.store.update("fixes", {"fix_id": fix}, {"state": "sending", "handoff_ref": "send_dead", "undo": {"sending_since": util.ago(minutes=40)}})
    assert remedy(client, of(w, "send_stuck"), "release_held").status_code == 200           # settles it: interrupted
    inc = of(w, "send_interrupted")
    assert remedy(client, inc, "retry_handoff", "approver", target=fix).status_code == 400
    sent = remedy(client, inc, "retry_handoff", "approver", "approver@example.invalid", target=fix, reason="Looked at the target: the page is not there.")
    assert sent.status_code == 200 and w.store.get("fixes", fix)["state"] in approvals.DONE
    assert w.store.select("activity_log", {"action": "incident.remedy", "subject": inc["id"]})[0]["detail"]["reason"].startswith("note_")


def test_reinstating_an_agent_needs_an_admin_and_a_reason(api):
    client, w, _ = api
    from agents.friday import agent as friday
    suspend_by_friday(w, "diagnoser")
    inc = of(w, "agent_suspended", "diagnoser")
    assert remedy(client, inc, "reinstate_agent", "approver", reason=REASON).status_code == 403
    assert remedy(client, inc, "reinstate_agent", reason="short").status_code == 400
    assert friday.health(w.store, "diagnoser")["state"] == "suspended"
    assert remedy(client, inc, "reinstate_agent", target="verifier", reason=REASON).status_code == 400        # not this incident's agent
    ok = remedy(client, inc, "reinstate_agent", reason=REASON)
    assert ok.status_code == 200 and ok.json()["status"] == "resolved" and friday.health(w.store, "diagnoser")["state"] == "active"
    assert w.store.select("activity_log", {"action": "agent.reinstated", "subject": "diagnoser"})[0]["actor"] == ADMIN
    assert w.store.select("activity_log", {"action": "incident.remedy", "subject": inc["id"]})[0]["detail"]["calls"] == "agents.friday.agent.reinstate"


def test_marking_alerts_seen_and_running_a_job_go_through_the_existing_routes(api):
    client, w, _ = api
    approvals.alert(w.store, "trust_drop", "Trust in gold.claims fell by 0.21", "gold.claims")
    inc = of(w, "alert", "trust_drop")
    assert remedy(client, inc, "alerts_seen", "governance").status_code == 403
    seen = remedy(client, inc, "alerts_seen")
    assert seen.status_code == 200 and seen.json()["status"] == "resolved" and w.store.count("alerts", {"seen": False}) == 0
    assert "alerts.seen" in actions(w.store, actor=ADMIN)

    from intake import pipeline as intake
    w.flags(genie_one_tracing=False)
    time.sleep(0.01)
    intake.run(w.store, w.base)
    inc = of(w, "intake")
    assert remedy(client, inc, "run_intake", "reviewer").status_code == 403
    still = remedy(client, inc, "run_intake")                 # the flag is still off: the job runs and the incident stays
    assert still.status_code == 200 and still.json()["status"] == "open"
    w.flags(genie_one_tracing=True)
    time.sleep(0.01)
    ran = remedy(client, inc, "run_intake")
    assert ran.status_code == 200 and ran.json()["status"] == "resolved"
    assert w.store.select("activity_log", {"action": "job.started", "subject": "intake", "actor": ADMIN})

    w.store.update("settings", {"key": "sources"}, {"value": {}})
    from core import living
    living.pulse(w.store, w.base, w.platform)
    safe = of(w, "safe_mode")
    assert safe["status"] == "open" and remedy(client, safe, "run_pulse").status_code == 200
    assert controls.safe_mode(w.store) and of(w, "safe_mode")["status"] == "open"          # the source is still gone: checking again does not switch safe mode off
    assert w.store.select("activity_log", {"action": "job.started", "subject": "pulse", "actor": ADMIN})


def test_scoring_again_and_working_the_queue_are_admin_remedies(api):
    client, w, _ = api
    run = {"run_id": util.new_id("evl"), "label": "Nightly check of the current rules", "subject": "current", "candidate": {}, "metrics": {"accuracy": 0.7, "escaped": 3, "n": 40},
           "baseline": None, "passed": False, "reasons": ["escaped errors rise from 0 to 3"], "by": "evals", "time": util.iso()}
    w.store.insert("eval_runs", run)           # as `evals.run` writes a failed night
    approvals.alert(w.store, "eval_regression", "The nightly evaluation did not pass: escaped errors rise from 0 to 3.", run["run_id"])
    inc = of(w, "eval_regression")
    assert remedy(client, inc, "rerun_evaluation", "governance").status_code == 403
    time.sleep(0.01)
    scored = remedy(client, inc, "rerun_evaluation")
    assert scored.status_code == 200 and "passed" in scored.json()["done"][0]["result"]
    assert w.store.select("activity_log", {"action": "eval.run", "actor": ADMIN})           # the existing route scored it, as this person
    assert scored.json()["status"] == ("resolved" if scored.json()["done"][0]["result"]["passed"] else "open")

    case = w.store.select("cases", {"state": "review"}, limit=1)[0]
    queue.enqueue(w.store, "advance", case["case_id"])
    w.store.update("cases", {"case_id": case["case_id"]}, {"updated_at": util.ago(hours=2)})
    late = of(w, "service_target", "Oldest case waiting to be worked")
    assert late["status"] == "open" and remedy(client, late, "run_workers", "approver").status_code == 403
    worked = remedy(client, late, "run_workers")
    assert worked.status_code == 200 and worked.json()["done"][0]["result"] == {"job": "investigate"}
    assert w.store.select("activity_log", {"action": "job.started", "subject": "investigate", "actor": ADMIN})
    assert of(w, "service_target", "Oldest case waiting to be worked") is None              # the queue was worked: the target is met, and no alert was ever raised for it


# ---- the audit trail ---------------------------------------------------------------------------------------------------
def test_the_audit_trail_is_for_governance_and_admins(api):
    client, w, _ = api
    for role in ("none", "reviewer", "approver"):
        assert client.get("/api/audit", headers=as_(role)).status_code == 403
        assert client.get("/api/audit/export", headers=as_(role)).status_code == 403
    for role in ("governance", "admin"):
        assert client.get("/api/audit", headers=as_(role)).status_code == 200


def test_the_audit_trail_filters_pages_and_shows_one_entry(api):
    client, w, _ = api
    activity(w.store, "auditor.person@example.invalid", "governance.decided", "case_audit_test", {"precedent": "prec_1", "reason": "Net revenue excludes refunds — agreed with finance."})
    get = lambda **q: client.get("/api/audit", headers=as_("governance"), params=q).json()   # noqa: E731
    everything = get()
    assert everything["total"] == w.store.count("activity_log") and len(everything["entries"]) == 50 and everything["pages"] == -(-everything["total"] // 50)
    times = [e["time"] for e in everything["entries"]]
    assert times == sorted(times, reverse=True)                               # newest first
    assert {"action": "governance.decided", "n": 1} in everything["facets"]["actions"] and "case" in [g["prefix"] for g in everything["facets"]["groups"]]
    second = get(page=2, page_size=20)
    assert second["page"] == 2 and len(second["entries"]) == 20 and not {e["activity_id"] for e in second["entries"]} & {e["activity_id"] for e in get(page=1, page_size=20)["entries"]}

    assert {e["actor"] for e in get(actor="auditor.person")["entries"]} == {"auditor.person@example.invalid"}
    fixes = get(action="fix.", page_size=200)
    assert fixes["total"] == sum(1 for a in w.store.select("activity_log", columns=["action"]) if a["action"].startswith("fix.")) > 0
    assert all(e["action"].startswith("fix.") for e in fixes["entries"])
    assert [e["action"] for e in get(subject="case_audit_test")["entries"]] == ["governance.decided"]
    assert [e["subject"] for e in get(q="excludes refunds")["entries"]] == ["case_audit_test"]          # free text over the detail
    assert [e["subject"] for e in get(q="refunds — agreed")["entries"]] == ["case_audit_test"]          # and not only in ASCII
    assert get(q="no entry says this")["total"] == 0

    middle = everything["entries"][len(everything["entries"]) // 2]["time"]
    newer, older = get(since=middle, page_size=200), get(until=middle, page_size=200)
    assert all(e["time"] >= middle for e in newer["entries"]) and all(e["time"] <= middle for e in older["entries"])
    assert newer["total"] + older["total"] >= everything["total"] and get(since=middle, until=middle)["total"] >= 1
    today = util.iso()[:10]
    assert get(since=today, until=today)["total"] == everything["total"]       # a bare day as `until` includes that day
    assert get(until="2001-01-01")["total"] == 0
    assert client.get("/api/audit", headers=as_("admin"), params={"since": "yesterday"}).status_code == 400

    one = everything["entries"][0]
    assert client.get(f"/api/audit/entry/{one['activity_id']}", headers=as_("governance")).json() == one
    assert client.get("/api/audit/entry/act_nothing", headers=as_("governance")).status_code == 404


def test_restricted_text_never_reaches_the_audit_screen_or_the_export(api):
    client, w, _ = api
    # No writer logs a question. If one ever did, the screen and the file must still not show it.
    activity(w.store, "careless.writer", "test.leak", "case_leak", {"question": "What did we pay Tariq Hussain last year?", "nested": [{"sql": "select * from payroll where name = 'Tariq'"}],
                                                                     "access_token": "dapi-123", "turn_id": "tr-1"})
    row = client.get("/api/audit", headers=as_("governance"), params={"action": "test.leak"}).json()["entries"][0]
    assert row["detail"] == {"question": "[withheld]", "nested": [{"sql": "[withheld]"}], "access_token": "[withheld]", "turn_id": "tr-1"}
    assert row["masked"] == ["access_token", "question", "sql"]
    for fmt in ("csv", "jsonl"):
        body = client.get("/api/audit/export", headers=as_("governance"), params={"format": fmt, "action": "test.leak"}).text
        assert "Tariq" not in body and "dapi-123" not in body and "[withheld]" in body
    # The source mapping logs column names under `question` and `answer`. Those are names, not text, and stay readable.
    mapping = client.get("/api/audit", headers=as_("admin"), params={"action": "setting.changed", "subject": "sources"}).json()["entries"]
    assert mapping and mapping[-1]["detail"]["value"]["traces"]["mapping"]["question"] == "request.question" and mapping[-1]["masked"] == []


def test_the_export_carries_the_same_filters_in_both_formats_and_is_itself_logged(api):
    client, w, _ = api
    who = "gov.person@example.invalid"
    want = [a for a in w.store.select("activity_log", order="time desc, activity_id desc") if a["action"].startswith("case.")]
    r = client.get("/api/audit/export", headers=as_("governance", who), params={"format": "csv", "action": "case."})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv") and "attachment" in r.headers["content-disposition"]
    assert r.headers["x-arbiter-export-matched"] == str(len(want)) and r.headers["x-arbiter-export-truncated"] == "false"
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0] == ["activity_id", "time", "actor", "action", "subject", "detail", "cost"]
    assert [x[0] for x in rows[1:]] == [a["activity_id"] for a in want]       # every match, once, newest first
    assert json.loads(rows[1][5]) == want[0]["detail"]

    j = client.get("/api/audit/export", headers=as_("governance", who), params={"format": "jsonl", "action": "case.", "q": "trigger"})
    lines = [json.loads(x) for x in j.text.splitlines()]
    assert j.headers["content-type"].startswith("application/x-ndjson") and lines and all(x["action"].startswith("case.") and "trigger" in x["detail"] for x in lines)
    assert set(lines[0]) == {"activity_id", "time", "actor", "action", "subject", "detail", "cost"}
    assert client.get("/api/audit/export", headers=as_("governance"), params={"format": "xlsx"}).status_code == 400

    logged = w.store.select("activity_log", {"action": "audit.exported", "actor": who}, order="time asc")
    assert [a["detail"]["format"] for a in logged] == ["csv", "jsonl"]         # who, and which filters
    assert logged[0]["detail"]["filters"] == {"action": "case."} and logged[0]["detail"]["rows"] == len(want) and logged[0]["detail"]["truncated"] is False
    typed = logged[1]["detail"]["filters"]              # what somebody typed may name a person: the log that is never deleted holds its id, the words are kept beside it
    assert typed["action"] == "case." and typed["q"].startswith("note_") and w.store.get("staff_notes", typed["q"])["text"] == "trigger"


def test_an_export_stops_at_its_cap_and_says_so(api, monkeypatch):
    client, w, _ = api
    from app.backend import enterprise
    monkeypatch.setattr(enterprise, "EXPORT_MAX", 7)
    monkeypatch.setattr(enterprise, "EXPORT_CHUNK", 3)
    newest = [a["activity_id"] for a in w.store.select("activity_log", {"action": "agent.run"}, order="time desc, activity_id desc", limit=7)]
    r = client.get("/api/audit/export", headers=as_("admin", ADMIN), params={"format": "jsonl", "action": "agent.run"})
    got = [json.loads(x)["activity_id"] for x in r.text.splitlines()]
    assert got == newest and r.headers["x-arbiter-export-truncated"] == "true" and r.headers["x-arbiter-export-cap"] == "7"
    last = w.store.select("activity_log", {"action": "audit.exported", "actor": ADMIN}, order="time desc", limit=1)[0]["detail"]
    assert last["truncated"] is True and last["rows"] == 7 and last["cap"] == 7 and last["matched"] > 7


def test_a_logged_value_cannot_become_a_spreadsheet_formula(api):
    client, w, _ = api
    activity(w.store, "=cmd|' /C calc'!A0", "test.formula", "+1+1", {})
    row = next(x for x in csv.reader(io.StringIO(client.get("/api/audit/export", headers=as_("admin"), params={"action": "test.formula"}).text)) if x[3] == "test.formula")
    assert row[2].startswith("'=") and row[4].startswith("'+")


# ---- search -----------------------------------------------------------------------------------------------------------
def groups(client, q, role="admin", email=None):
    r = client.get("/api/search", headers=as_(role, email), params={"q": q})
    assert r.status_code == 200
    return {g["type"]: g["items"] for g in r.json()["groups"]}


def test_search_finds_cases_fixes_incidents_agents_and_audit_actions(api):
    client, w, _ = api
    case = w.store.select("cases", {"planted": False}, order="priority desc", limit=1)[0]
    word = max(case["search"].split(), key=len)
    found = groups(client, word)
    assert case["case_id"] in [i["id"] for i in found["case"]] and found["case"][0]["to"].startswith("/cases/")
    assert [i["id"] for i in groups(client, case["case_id"][:11])["case"]][0].startswith(case["case_id"][:11])        # by id
    assert groups(client, case["pattern_key"].split()[0])["case"]                                                   # by pattern
    fix = w.store.select("fixes", limit=1)[0]
    by_title = groups(client, fix["title"][:14])["fix"]
    assert fix["title"] in [i["title"] for i in by_title] and by_title[0]["to"] == f"/desk/{by_title[0]['id']}"
    assert [i["id"] for i in groups(client, fix["fix_id"])["fix"]] == [fix["fix_id"]]
    set_aside(w, case["case_id"], "SearchableError")
    from app.backend import enterprise
    enterprise._incident_cache.clear()                       # search reuses the derived incidents for a few seconds
    inc = groups(client, "searchableerror")["incident"]
    assert inc[0]["id"] == incidents.incident_id("set_aside", "SearchableError") and inc[0]["to"] == f"/incidents/{inc[0]['id']}"
    assert [i["id"] for i in groups(client, "verif")["agent"]] == ["verifier"]
    assert "verdict.issued" in [i["id"] for i in groups(client, "verdict.")["audit"]]
    assert groups(client, "v") == {} and groups(client, "zzzz nothing matches this") == {}


def test_search_gives_each_role_only_what_it_may_see(api):
    client, w, _ = api
    assert "audit" in groups(client, "verdict.", "governance")
    for role in ("reviewer", "approver"):
        seen = groups(client, "verdict.", role)
        assert "audit" not in seen                           # the audit trail is governance and admin only
        assert "agent" in groups(client, "verifier", role)
    # Someone with no role: their own feedback, and nothing about anyone else's cases.
    from app.backend import views
    from core import privacy
    me, other = "finance.01@example.invalid", "nobody.at.all@example.invalid"
    mine = views.my_feedback(w.store, privacy.hash_person(me, w.cfg))["feedback"]
    assert mine, "the invented person has feedback"
    word = max(mine[0]["question"].lower().split(), key=len).strip("?.,")
    own = groups(client, word, "none", me)
    assert list(own) == ["feedback"] and all(i["to"] == "/my-feedback" for i in own["feedback"])
    assert {i["id"] for i in own["feedback"]} <= {m["turn_id"] for m in mine}
    assert "case" in groups(client, word, "reviewer")                         # the same word finds cases for staff
    assert groups(client, word, "none", other) == {}                          # and nothing for a stranger
    for q in ("case_", "fix_", "verifier", "verdict.", "set aside"):
        assert groups(client, q, "none", other) == {}
