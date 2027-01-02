"""Incidents: what an operator owns when something breaks.

An incident is a *read model*. Nothing here is a new source of truth: every
incident is derived, on each read, from records Arbiter already writes (the
alerts, the append-only activity log, the work queue, fixes, agent health, the
stop switch and safe mode, evaluation runs and the service targets). An
incident groups the signals that belong to one problem (five cases set aside
with the same error are one incident, not five alerts) and says:

* how bad it is (`severity`, by the rules in `SEVERITY_RULES`);
* whether it still holds (`status`): **open** while the underlying condition
  holds, **acknowledged** when a person has taken it, **resolved** as soon as
  the condition no longer holds. Nobody closes an incident by hand; it closes
  when the thing is fixed;
* what happened, in order, and who did what (`timeline`);
* the likely cause in plain words, the steps from `docs/runbook.md`, and the
  remedies that apply. A remedy is only ever a name here: the app carries it
  out by calling the function that already exists for it, with that function's
  own role check and guards.

Acknowledgements, owners, notes and remedies are themselves entries in the
activity log (`incident.acknowledged`, `incident.assigned`, `incident.note`,
`incident.remedy`, subject = the incident id), so they cannot be edited later
and they show up in the audit trail like everything else.

This module only reads the board, except for those four log entries.
"""
from __future__ import annotations

import hashlib
import re
from datetime import timedelta

from core import approvals, breaker, controls, util
from core.log import activity, setting

LOOKBACK_DAYS = 30              # resolved incidents older than this drop off the list
MAX_LOOKBACK_DAYS = 90
MANY = 5                        # this many cases or fixes in one incident reads as an outage, not a bad case
TIMELINE_MAX = 200
MIN_REASON = 10

SEVERITIES = ("critical", "major", "minor")
STATUSES = ("open", "acknowledged", "resolved")

SEVERITY_RULES = {
    "critical": "Arbiter as a whole is stopped or blind: the stop switch or safe mode is on, a backup was put back and not yet checked, intake is not reading, "
                f"or {MANY} or more cases or fixes are stuck for the same reason at once, or failed within one hour of each other (an outage, not one bad case).",
    "major": "Specific work has failed and will not recover by itself: a case set aside after every retry, a fix that could not be sent "
             "or whose send was interrupted, an agent suspended, the nightly evaluation worse than its reference, a service target missed, "
             "records that disagree and cannot be repaired, a log that does not match its seals, a planted case missed or the overturn rate over its threshold.",
    "minor": "Arbiter has already put itself in a safe state or the signal is informational: an auto mode returned to manual, a send "
             "waiting for the next worker run, a service that does not answer (cases wait for it and lose nothing), traffic above the design rate, a drop in trust, any other alert nobody has read yet.",
}

# What can be done from the incident. `calls` names the existing function the app calls; `roles` is the role that
# function's own route already requires. A reason is required where the function requires one, and where sending
# again could deliver something twice.
REMEDIES: dict[str, dict] = {
    "retry_work": {"label": "Retry", "roles": ("admin",), "needs_reason": False, "targets": "work",
                   "calls": "core.queue.retry", "confirm": "The case goes back in the queue with a clean count. Do this when the cause was outside Arbiter (warehouse down, Genie throttling)."},
    "retry_handoff": {"label": "Send again", "roles": ("approver", "admin"), "needs_reason": False, "targets": "fix",
                      "calls": "core.approvals.retry_handoff", "confirm": "The fix is sent to its target again. If outbound actions are off or the stop switch is on it is held, not sent."},
    "release_held": {"label": "Send what is waiting", "roles": ("admin",), "needs_reason": False, "targets": None,
                     "calls": "core.approvals.release_held", "confirm": "Approved fixes that are waiting, and failed sends that may still be tried, are sent now. Sends that were interrupted are settled: finished if the target has them, marked interrupted if that is unknown. Nothing leaves while outbound is off or the stop switch is on."},
    "reinstate_agent": {"label": "Reinstate", "roles": ("admin",), "needs_reason": True, "targets": "agent",
                        "calls": "agents.friday.agent.reinstate", "confirm": "The agent works cases again with its strikes cleared. Fix the cause and run the agent's tests first."},
    "release_stop": {"label": "Release the stop switch", "roles": ("admin",), "needs_reason": True, "targets": None,
                     "calls": "core.controls.set_stop, then core.approvals.release_held", "confirm": "Investigations, reruns and auto mode start again, and held fixes go out if outbound actions are on."},
    "run_pulse": {"label": "Check the dependencies again", "roles": ("admin",), "needs_reason": False, "targets": None,
                  "calls": "jobs.run.job('pulse')", "confirm": "The pulse reads every source again. Safe mode ends by itself when every critical check passes; this never switches it off by hand."},
    "run_intake": {"label": "Run intake now", "roles": ("admin",), "needs_reason": False, "targets": None,
                   "calls": "jobs.run.job('intake')", "confirm": "Intake reads the sources once. It is safe to run twice. In a workspace this belongs to the job identity and is refused here."},
    "run_workers": {"label": "Work the queue now", "roles": ("admin",), "needs_reason": False, "targets": None,
                    "calls": "jobs.run.job('investigate')", "confirm": "One worker run: queued cases are investigated. In a workspace this belongs to the job identity and is refused here."},
    "rerun_evaluation": {"label": "Score again", "roles": ("admin",), "needs_reason": False, "targets": None,
                         "calls": "core.evals.freeze, then core.evals.run", "confirm": "The current rules are scored against the labelled set again. The reference does not move unless the run is accepted."},
    "alerts_seen": {"label": "Mark all alerts as seen", "roles": ("admin",), "needs_reason": False, "targets": None,
                    "calls": "core.approvals.alerts_seen", "confirm": "Every unread alert in Arbiter is marked as seen, not only the ones in this incident. Alerts are kept; nothing else changes."},
}

RUNBOOK: dict[str, dict] = {
    "set_aside": {"section": "A case was set aside", "steps": [
        "Open the worker task's log in the Jobs screen and search for the case id. Only the kind of error is kept here, because its text can quote a question.",
        "If the cause was outside Arbiter (warehouse down, Genie throttling), press Retry. The case starts again with a clean count.",
        "If the same case fails again, leave it set aside and open it: a person can still review and close it by hand. Report the error; it is a bug.",
        "Nothing is lost while a case is set aside. It is simply not being worked."]},
    "send_failed": {"section": "A fix could not be sent", "steps": [
        "Arbiter tries three times by itself, then raises an alert and stops.",
        "Fix the connector, then press Send again as an approver or admin. A worker sends it at its next run and its case then moves on by itself."]},
    "send_interrupted": {"section": "A fix could not be sent", "steps": [
        "The worker stopped in the middle of sending. Arbiter does not send it again by itself, because the target may already have it.",
        "Look at the target first. If the fix is not there, press Send again.",
        "If it is there, leave the fix as it is and review the case by hand."]},
    "send_stuck": {"section": "A fix could not be sent", "steps": [
        "A send was claimed and has not finished. The next worker run settles it: finished if the target has it, marked interrupted if that is unknown.",
        "An admin can settle it now with Send what is waiting."]},
    "agent_suspended": {"section": "FRIDAY suspended an agent", "steps": [
        "The guardrail log on the FRIDAY page says what the agent did. While it is suspended, cases that need it go to a person.",
        "Fix the cause (usually a prompt or a platform change) and run the agent's tests.",
        "Then Reinstate, with a reason."]},
    "stop_switch": {"section": "Stop everything", "steps": [
        "While the stop switch is on, no case is investigated, reruns stop, auto mode stops and approved fixes are held. Intake keeps reading, so cases wait and nothing is lost.",
        "Release it with a reason once the cause is dealt with. Waiting cases are then worked and held fixes go out if outbound is on."]},
    "safe_mode": {"section": "Every day", "steps": [
        "A failing critical check put Arbiter in safe mode by itself: reruns and outbound actions pause, intake continues.",
        "Operations, Health checks shows which source cannot be read. Restore it (attach the table, or grant the app's identity SELECT).",
        "Safe mode ends by itself at the next pulse once every critical check passes."]},
    "eval_regression": {"section": "The nightly evaluation got worse", "steps": [
        "Quality shows the run, what it was compared with, and the cases it got wrong.",
        "New labels that disagree with the rules mean people are overturning a kind of verdict: that is the signal.",
        "If one rule is behind it, put it under standing review or change rules/challenger.yaml and compare.",
        "Do not relax the reference. It moves only when a better run is accepted."]},
    "dependency_down": {"section": "Something Arbiter depends on is down", "steps": [
        "Nothing has to be done in Arbiter. Cases that need this service wait, keep all their attempts and go on by themselves when it answers.",
        "Look at the service itself: its status page, its quota, the warehouse or the endpoint in your workspace.",
        "System health shows how many cases wait and when the next test call is made (at most 15 minutes apart).",
        "If a case waits longer than 12 hours System health reports a missed target. Tell the people whose cases wait."]},
    "invariant_broken": {"section": "The records do not agree", "steps": [
        "The hourly check found rows that contradict each other and that it could not put right by itself. The alert names the rule.",
        "A send that is undecided: look at the target, then settle the fix on the approval desk.",
        "Anything else: open the case named in the alert. If its page looks right, run the reconcile job once; it checks again.",
        "If it comes back, report it with the error reference from the job log. It is a bug."]},
    "recovery": {"section": "Put a backup back", "steps": [
        "Arbiter is stopped on purpose: its tables are older than the world.",
        "Fixes marked check at target may already have been delivered. Look at each target, then settle each fix on the approval desk.",
        "Drafts sent after the backup was made are named in the entry. Their cases are drafted again: do not approve what the person already received.",
        "Switch on again, on the Admin screens, what was switched off to be safe and is still wanted. If the entry says that roles came from the backup, check who holds one.",
        "Erase again what was erased for a person since the backup was made.",
        "Then release the stop switch. Intake reads everything since the backup again by itself."]},
    "intake": {"section": "Jobs", "steps": [
        "Check the intake job's last runs in the Jobs screen. Intake is safe to run twice and safe to run again after it failed half-way.",
        "If intake says it read nothing, the reason is in the entry: the tracing flag is off, or no trace table is attached (Admin, Sources).",
        "Nothing already read is lost, but new complaints are not seen until intake runs."]},
    "service_target": {"section": "A service target was missed", "steps": [
        "Oldest case waiting: check the intake job's last runs. If it is healthy and the queue keeps growing, add workers in databricks.yml and deploy.",
        "Time to a verdict: System health, working time of one investigation. If one investigation takes minutes, see docs/scale.md.",
        "Share held for a person: evidence is missing (reruns off, an agent suspended) or the review threshold is high.",
        "Peak responses in one hour: nothing breaks at once. Re-run the load test at the new rate before trusting the targets."]},
    "auto_suspended": {"section": "Auto mode suspended itself", "steps": [
        "Admin, Approval modes shows the type as suspended with the reason.",
        "Read the case, fix the cause, then set the type back to auto by hand. It never re-enables itself."]},
    "alert": {"section": "What you are told, and what you are not", "steps": [
        "Read the alert and open its subject. Mark alerts as seen once someone has taken them."]},
}

_ALERT_KINDS = {"work_dead": "set_aside", "handoff_failed": "send_failed", "handoff_interrupted": "send_interrupted", "agent_suspended": "agent_suspended",
                "safe_mode": "safe_mode", "eval_regression": "eval_regression", "service_target": "service_target", "auto_suspended": "auto_suspended",
                "dependency_down": "dependency_down", "invariant_broken": "invariant_broken"}
_MAJOR_ALERTS = {"planted_missed": "the quality of verdicts is in question", "overturn_rate": "the quality of verdicts is in question",
                 "undo_by_hand": "a change that was found harmful may still be live", "audit_chain_broken": "a line in the record of who did what was changed, and nobody has said how"}
_ALERT_TITLES = {"undo_by_hand": "A change taken back may still be live", "audit_chain_broken": "The activity log does not match its seals"}
_ACTIONS = ["work.dead", "work.requeued", "work.retry", "work.lease_expired", "fix.handoff_failed", "fix.handoff_interrupted", "fix.handoff_retried",
            "fix.handed_off", "agent.suspended", "agent.reinstated", "stop_switch.on", "stop_switch.off", "eval.run", "intake.skipped",
            "approval.auto_suspended", "approval.mode_set", "alerts.seen", "job.started",
            "breaker.opened", "breaker.closed", "reconcile.repaired", "backup.restored"]
# Targets that already have an incident of their own: they raise its severity instead of opening a second one.
_TARGET_SET_ASIDE, _TARGET_INTAKE = "Cases set aside after every retry failed", "Minutes since intake last read the sources"
_TARGET_CHECKS = "Checks of benchmark questions set aside after every retry failed"
_TARGET_PEAK, _TARGET_OLDEST = "Peak responses in one hour, against the design rate", "Oldest case waiting to be worked"


class IncidentError(ValueError):
    pass


def incident_id(kind: str, key: str = "") -> str:
    """Stable for one problem: the same kind and grouping key always give the same id."""
    return f"inc-{kind.replace('_', '-')}" + (f"-{hashlib.sha1(key.encode()).hexdigest()[:8]}" if key else "")


def _words(s) -> str:
    return str(s or "").replace("_", " ")


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


class _Buckets(dict):
    """The incidents being put together, by id. Calling it returns the bucket for a kind and grouping key."""

    def __call__(self, kind: str, key: str = "") -> "_Bucket":
        b = _Bucket(kind, key)
        return self.setdefault(b.id, b)

    def of(self, *kinds: str) -> list["_Bucket"]:
        return [b for b in list(self.values()) if b.kind in kinds]


class _Bucket:
    """Everything known about one incident while it is being put together."""

    def __init__(self, kind: str, key: str = ""):
        self.kind, self.key, self.id = kind, key, incident_id(kind, key)
        self.events: list[dict] = []        # the timeline
        self.signals: list[str] = []        # times the problem was seen
        self.resolves: list[str] = []       # times something was done that could end it
        self.active = False
        self.since: str | None = None       # when the condition that holds now began, where a record says so exactly
        self.fallback: str | None = None    # a time to show when nothing better is recorded; never used to judge an acknowledgement
        self.work: dict[str, dict] = {}     # set-aside work items, by work id
        self.cases: dict[str, None] = {}
        self.fixes: dict[str, dict] = {}
        self.agents: dict[str, None] = {}
        self.unseen = 0
        self.title = self.cause = ""
        self.severity, self.why = "minor", ""
        self.remedies: list[dict] = []
        self.notes: list[str] = []          # plain sentences an operator should read before acting

    def event(self, time, source, actor, action, text, subject="", ref=None, signal=False, resolve=False):
        if not time:
            return
        self.events.append({"time": time, "source": source, "actor": actor or "", "action": action, "text": text, "subject": subject or "", "ref": ref})
        if signal:
            self.signals.append(time)
        if resolve:
            self.resolves.append(time)


def _say(a: dict) -> str:
    """One activity entry in plain words."""
    d, act, sub = a.get("detail") or {}, a["action"], a.get("subject") or ""
    if act == "work.dead":
        return f"Case {sub} was set aside after {d.get('attempts', '?')} failed attempts ({d.get('error') or 'unknown error'})."
    if act == "work.retry":
        return f"Attempt {d.get('attempts', '?')} on case {sub} failed ({d.get('error') or 'unknown error'}); retry in {d.get('retry_in_seconds', '?')} s."
    if act == "work.lease_expired":
        return f"The worker holding case {sub} stopped answering (attempt {d.get('attempts', '?')})."
    if act == "work.requeued":
        return f"Case {sub} was put back in the queue."
    if act == "fix.handoff_failed":
        return f"Sending fix {sub} failed ({d.get('error') or 'unknown error'}), try {d.get('tries', '?')}."
    if act == "fix.handoff_interrupted":
        return f"The send of fix {sub} was interrupted: its worker stopped and whether the target received it is unknown."
    if act == "fix.handoff_retried":
        return f"Fix {sub} was sent again by a person."
    if act == "fix.handed_off":
        return f"Fix {sub} was delivered to {d.get('target') or 'its target'}."
    if act == "agent.suspended":
        return f"The {sub} agent was suspended by a person: {d.get('reason') or 'no reason recorded'}"
    if act == "agent.reinstated":
        return f"The {sub} agent was reinstated: {d.get('reason') or 'no reason recorded'}"
    if act == "breaker.opened":
        return f"{breaker.DEPENDENCIES.get(sub, _words(sub)).capitalize()} stopped answering after {d.get('failures', '?')} failed calls in a row."
    if act == "breaker.closed":
        return f"{breaker.DEPENDENCIES.get(sub, _words(sub)).capitalize()} answers again" + (f" after {d['minutes']} minutes" if d.get("minutes") is not None else "") + f"; {_plural(int(d.get('released') or 0), 'waiting case')} released."
    if act == "reconcile.repaired":
        return f"The hourly check repaired {_plural(int(d.get('count') or 0), 'record')}: {_words(sub)}."
    if act == "backup.restored":
        return f"The backup made at {d.get('made_at')} was put back. {_plural(len(d.get('check_at_target') or []), 'fix', 'fixes')} to check at the target."
    if act.startswith("guard."):
        tail = "; FRIDAY suspended the agent" if d.get("action") == "suspended" else f"; {_words(d.get('action'))}" if d.get("action") else ""
        return f"Guardrail {_words(act[6:])} on the {d.get('agent') or 'unknown'} agent{tail}."
    if act == "stop_switch.on":
        return f"The stop switch was turned on: {d.get('reason') or 'no reason recorded'}"
    if act == "stop_switch.off":
        return f"The stop switch was released: {d.get('reason') or 'no reason recorded'}"
    if act == "setting.changed" and sub == "safe_mode":
        v = d.get("value") or {}
        return ("Safe mode went on: " if v.get("on") else "Safe mode ended: ") + str(v.get("reason") or "no reason recorded")
    if act == "eval.run":
        return f"Evaluation run {sub}: {'passed' if d.get('passed') else 'did not pass'}, accuracy {d.get('accuracy')}, {d.get('escaped')} escaped of {d.get('n')}."
    if act == "intake.skipped":
        return f"Intake read nothing: {d.get('skipped') or 'no reason recorded'}."
    if act == "intake.run":
        return f"Intake ran: {d.get('turns', 0)} responses read, {d.get('cases_opened', 0)} cases opened."
    if act == "approval.auto_suspended":
        return f"Auto mode for {_words(sub)} returned to manual: {d.get('reason') or 'no reason recorded'}"
    if act == "approval.mode_set":
        return f"Approval mode for {_words(sub)} was set to {d.get('mode')}."
    if act == "incident.acknowledged":
        return "Acknowledged" + (f", owner {d['owner']}" if d.get("owner") else "") + (f": {d['note']}" if d.get("note") else ".")
    if act == "incident.assigned":
        return f"Assigned to {d.get('owner') or 'nobody'}."
    if act == "incident.note":
        return str(d.get("note") or "")
    if act == "incident.remedy":
        o = d.get("outcome") or {}
        failed = f", {len(o['failed'])} refused" if o.get("failed") else ""
        return f"Remedy \"{d.get('label') or d.get('remedy')}\" carried out ({o.get('done', 0)} done{failed})" + (f": {d['reason']}" if d.get("reason") else ".")
    return _words(act)


def _burst(times: dict[str, str], minutes: int = 60) -> int:
    """The most different items that failed within one hour of each other. Seven failures over a month are seven
    bad items; seven in one hour are an outage."""
    stamps = sorted(util.parse_ts(t) for t in times.values() if t)
    best = 0
    for i, start in enumerate(stamps):
        best = max(best, sum(1 for t in stamps[i:] if t - start <= timedelta(minutes=minutes)))
    return best


def _remedy(name: str, targets: list[dict] | None = None, available: bool = True, why_not: str = "") -> dict:
    spec = REMEDIES[name]
    return {"name": name, "label": spec["label"], "roles": list(spec["roles"]), "needs_reason": spec["needs_reason"], "confirm": spec["confirm"],
            "calls": spec["calls"], "target_kind": spec["targets"], "targets": targets or [], "available": bool(available), "why_not": why_not}


# ---- derivation ------------------------------------------------------------------------------------------------------
def derive(store, cfg, days: int = LOOKBACK_DAYS) -> list[dict]:
    """Every incident of the last `days` days: those that still hold, and those that held and no longer do."""
    days = max(1, min(MAX_LOOKBACK_DAYS, int(days or LOOKBACK_DAYS)))
    since = util.ago(days=days)
    bucket = _Buckets()

    alerts = {a["alert_id"]: a for a in store.select("alerts", {"time": (">=", since)}, order="time asc")}
    for a in store.select("alerts", {"seen": False}):            # an unread alert counts however old it is
        alerts.setdefault(a["alert_id"], a)
    acts = store.select("activity_log", {"time": (">=", since), "action": ("in", _ACTIONS)}, order="time asc")
    acts += store.select("activity_log", {"time": (">=", since), "action": ("like", "guard.%")}, order="time asc")
    acts += store.select("activity_log", {"time": (">=", since), "action": "setting.changed", "subject": "safe_mode"}, order="time asc")
    by_action: dict[str, list[dict]] = {}
    for a in acts:
        by_action.setdefault("guard" if a["action"].startswith("guard.") else a["action"], []).append(a)
    halted = controls.halted(store)
    outbound = bool(cfg.flag("outbound"))
    held_note = ("The stop switch or safe mode is on: a fix that is sent again is held, not sent." if halted else
                 "" if outbound else "Outbound actions are switched off (Admin, Feature switches): a fix that is sent again is held, not sent.")

    _set_aside(store, bucket, by_action, alerts)
    _sends(store, bucket, by_action, alerts, held_note)
    _agents(store, bucket, by_action, alerts)
    _stop_and_safe(store, bucket, by_action, alerts)
    _dependencies(store, bucket, by_action, alerts)
    _records(store, bucket, by_action, alerts)
    _recovery(store, bucket, by_action)
    _evaluation(store, bucket, by_action, alerts)
    _intake(store, cfg, bucket, by_action, since)
    _targets(store, cfg, bucket, alerts)
    _auto_modes(cfg, bucket, by_action, alerts)
    _other_alerts(bucket, by_action, alerts)

    # What people did about each incident. Read without a time limit: an acknowledgement must not expire.
    people: dict[str, list[dict]] = {}
    for a in store.select("activity_log", {"action": ("like", "incident.%")}, order="time asc"):
        people.setdefault(a["subject"], []).append(a)
    unseen_total = sum(1 for a in alerts.values() if not a["seen"])
    out = [_finish(b, people.get(b.id) or [], unseen_total) for b in bucket.values() if b.active or b.signals]
    order = {s: i for i, s in enumerate(STATUSES)}
    sev = {s: i for i, s in enumerate(SEVERITIES)}
    out.sort(key=lambda i: i["last_seen"] or "", reverse=True)
    out.sort(key=lambda i: (order[i["status"]], sev[i["severity"]]))
    return out


def _alert_event(b: _Bucket, a: dict) -> None:
    b.event(a["time"], "alert", "arbiter", "alert." + a["kind"], a["message"], a["subject"], a["alert_id"], signal=True)
    b.unseen += 0 if a["seen"] else 1


def _is_case(subject) -> bool:
    return str(subject or "").startswith("case")


def _set_aside(store, bucket, by_action, alerts) -> None:
    dead = store.select("work", {"state": "dead"}, order="updated_at desc")
    error_of: dict[str, str] = {}                  # case -> the kind of error it was last set aside with
    died: dict[str, dict[str, str]] = {}           # incident -> case -> when it was last set aside
    named = {a["subject"] for a in by_action.get("work.dead", [])} | {a["subject"] for a in alerts.values() if a["kind"] == "work_dead"} | {w["subject"] for w in dead}
    checks = {w["subject"] for w in store.select("work", {"kind": ("!=", "advance"), "subject": ("in", sorted(named - {None}))}, columns=["subject"])} if named else set()     # not a case: a check of a benchmark question
    for a in by_action.get("work.dead", []):
        err = str((a["detail"] or {}).get("error") or "unknown")
        error_of[a["subject"]] = err
        b = bucket("set_aside", err)
        died.setdefault(b.id, {})[a["subject"]] = a["time"]
        if a["subject"] not in checks:
            b.cases[a["subject"]] = None
        b.event(a["time"], "activity", a["actor"], a["action"], _say(a), a["subject"], a["activity_id"], signal=True)
    for w in dead:
        err = str(w["error"] or "unknown")
        error_of[w["subject"]] = err
        b = bucket("set_aside", err)
        b.active = True
        b.since = min(b.since or w["updated_at"], w["updated_at"]) if w["updated_at"] else b.since
        b.work[w["work_id"]] = {"id": w["work_id"], "label": w["subject"], "case_id": w["subject"] if w["kind"] == "advance" else None, "attempts": w["attempts"]}
    for kind in ("work.retry", "work.lease_expired", "work.requeued"):
        for a in by_action.get(kind, []):
            if a["subject"] in error_of:
                bucket("set_aside", error_of[a["subject"]]).event(a["time"], "activity", a["actor"], a["action"], _say(a), a["subject"], a["activity_id"], resolve=kind == "work.requeued")
    for a in alerts.values():
        if a["kind"] == "work_dead":
            b = bucket("set_aside", error_of.get(a["subject"], "unknown"))
            if a["subject"] and a["subject"] not in checks:
                b.cases[a["subject"]] = None
            _alert_event(b, a)
    for b in bucket.of("set_aside"):
        work = list(b.work.values())
        if b.active:
            b.cases = {w["label"]: None for w in work if w["case_id"]}        # what is set aside now, not what once was
        n = len(work) if b.active else len(b.cases) or len(died.get(b.id) or {})
        together = n if b.active else _burst(died.get(b.id) or {})
        what = "case" if any(w["case_id"] for w in work) or b.cases else "check"
        others = sum(1 for w in work if not w["case_id"]) if what == "case" else 0
        also = f" and {_plural(others, 'check')}" if others else ""
        b.title = f"{_plural(n - others, what)}{also} set aside after every retry failed ({b.key})"
        b.cause = (f"Each of these {what}s failed {'' if b.key == 'lease expired' else 'with the same kind of error, '}"
                   f"{b.key}, on every attempt, so the queue stopped retrying. " +
                   ("The worker holding the case stopped answering each time: the case may be killing its worker (too slow, too large) or the workers are being stopped."
                    if b.key == "lease expired" else
                    "When many cases fail together the cause is usually outside Arbiter: the warehouse, Genie One or a model endpoint was down or throttling. One case failing alone is more likely a bug in how that case is handled."))
        b.severity, b.why = ("critical", f"{together} {what}s were set aside together for the same reason: an outage, not one bad case") if together >= MANY else ("major", "work failed every retry and waits for a person")
        b.remedies = [_remedy("retry_work", work, b.active, "" if b.active else "nothing is set aside any more")]


def _sends(store, bucket, by_action, alerts, held_note) -> None:
    group_of: dict[str, tuple[str, str]] = {}         # fix -> (kind, key) it was last seen failing as
    failed_at: dict[str, str] = {}                    # fix -> when it last failed
    first_failed: dict[str, dict[str, str]] = {}      # incident -> fix -> when it first failed
    for a in by_action.get("fix.handoff_failed", []):
        group_of[a["subject"]] = ("send_failed", str((a["detail"] or {}).get("error") or "unknown"))
        failed_at[a["subject"]] = a["time"]
        b = bucket(*group_of[a["subject"]])
        first_failed.setdefault(b.id, {}).setdefault(a["subject"], a["time"])
        b.fixes.setdefault(a["subject"], {})
        b.event(a["time"], "activity", a["actor"], a["action"], _say(a), a["subject"], a["activity_id"], signal=True)
    for a in by_action.get("fix.handoff_interrupted", []):
        group_of[a["subject"]] = ("send_interrupted", "")
        failed_at[a["subject"]] = a["time"]
        b = bucket("send_interrupted")
        first_failed.setdefault(b.id, {}).setdefault(a["subject"], a["time"])
        b.fixes.setdefault(a["subject"], {})
        b.event(a["time"], "activity", a["actor"], a["action"], _say(a), a["subject"], a["activity_id"], signal=True)
    now_failed: dict[str, list[dict]] = {}
    for f in store.select("fixes", {"state": "failed"}, columns=["fix_id", "case_id", "title", "type", "state", "handoff_ref", "undo", "decided_at"]):
        ref = str(f["handoff_ref"] or "")
        group_of[f["fix_id"]] = ("send_interrupted", "") if ref == "interrupted" else ("send_failed", ref[7:].strip() if ref.startswith("error:") else "unknown")
        b = bucket(*group_of[f["fix_id"]])
        b.active = True
        at = failed_at.get(f["fix_id"])
        if at:
            b.since = min(b.since or at, at)
        elif f["decided_at"]:
            b.fallback = min(b.fallback or f["decided_at"], f["decided_at"])
        now_failed.setdefault(b.id, []).append(f)
    cutoff = util.iso(util.now() - timedelta(minutes=approvals.SENDING_TIMEOUT_MINUTES))
    stuck = []
    for f in store.select("fixes", {"state": "sending"}, columns=["fix_id", "case_id", "title", "type", "state", "handoff_ref", "undo", "decided_at"]):
        claimed = (f.get("undo") or {}).get("sending_since") or f["decided_at"]
        if claimed and claimed < cutoff:
            stuck.append((f, claimed))
    for kind in ("fix.handoff_retried", "fix.handed_off"):
        for a in by_action.get(kind, []):
            if a["subject"] in group_of:
                bucket(*group_of[a["subject"]]).event(a["time"], "activity", a["actor"], a["action"], _say(a), a["subject"], a["activity_id"], resolve=True)
    for a in alerts.values():
        if a["kind"] in ("handoff_failed", "handoff_interrupted"):
            b = bucket(*group_of.get(a["subject"], ("send_failed", "unknown") if a["kind"] == "handoff_failed" else ("send_interrupted", "")))
            if a["subject"]:
                b.fixes.setdefault(a["subject"], {})
            _alert_event(b, a)
    if stuck:
        b = bucket("send_stuck")
        b.active = True
        for f, claimed in stuck:
            b.since = min(b.since or claimed, claimed)
            b.fixes[f["fix_id"]] = f
        b.title = f"{_plural(len(stuck), 'send')} claimed and not finished"
        b.cause = (f"A worker claimed {_plural(len(stuck), 'fix', 'fixes')} to send more than {approvals.SENDING_TIMEOUT_MINUTES} minutes ago and never recorded the result. "
                   "Either the worker stopped in the middle, or it delivered the fix and failed to write that down. The next worker run settles which.")
        b.severity, b.why = "minor", "the next worker run settles it by itself"
        b.remedies = [_remedy("release_held")]
        if held_note:
            b.notes.append(held_note.replace("a fix that is sent again is held, not sent", "nothing is settled or sent until that changes"))
    for b in bucket.of("send_failed", "send_interrupted"):
        current = now_failed.get(b.id) or []
        if b.active:
            b.fixes = {f["fix_id"]: f for f in current}
        else:
            known = {f["fix_id"]: f for f in store.select("fixes", {"fix_id": ("in", list(b.fixes))}, columns=["fix_id", "case_id", "title", "type", "state"])} if b.fixes else {}
            b.fixes = {fid: known.get(fid) or {"fix_id": fid, "case_id": None, "title": "(no longer on the board)", "state": "gone"} for fid in b.fixes}
        n = len(b.fixes)
        together = n if b.active else _burst(first_failed.get(b.id) or {})
        targets = [{"id": f["fix_id"], "label": f.get("title") or f["fix_id"], "case_id": f.get("case_id")} for f in current]
        if b.kind == "send_interrupted":
            b.title = f"{_plural(n, 'send')} interrupted: the target may or may not have {'it' if n == 1 else 'them'}"
            b.cause = ("The worker stopped in the middle of sending. Arbiter does not send again by itself, because the target may already have the fix "
                       "and a second send would deliver it twice. A person has to look at the target.")
            b.severity, b.why = ("critical", f"{together} sends were interrupted together") if together >= MANY else ("major", "a person must check the target before anything is sent again")
            r = _remedy("retry_handoff", targets, b.active, "" if b.active else "no interrupted send is left")
            r["needs_reason"] = True
            r["confirm"] = "Only send again after looking at the target and finding the fix is NOT there. If it is there, leave the fix as it is and review the case by hand. Say what you checked."
            b.remedies = [r]
        else:
            tries = [int((f.get("undo") or {}).get("handoff_tries") or 0) for f in current]
            waiting = sum(1 for t in tries if 0 < t < approvals.MAX_HANDOFF_TRIES)
            b.title = f"{_plural(n, 'fix', 'fixes')} could not be sent ({b.key})"
            b.cause = (f"The connector raised {b.key} when Arbiter tried to deliver the fix. Arbiter tries {approvals.MAX_HANDOFF_TRIES} times by itself, then stops and waits for a person. "
                       "The usual causes are the target being down, a changed address, or an expired secret for the connector.")
            b.severity, b.why = ("critical", f"{together} fixes failed to send together for the same reason: the connector was down") if together >= MANY else ("major", "an approved fix has not reached its target")
            b.remedies = [_remedy("retry_handoff", targets, b.active, "" if b.active else "no failed send is left"),
                          _remedy("release_held", None, b.active and waiting > 0, "" if waiting else "no failed send has tries left; use Send again")]
        if held_note and b.active:
            b.notes.append(held_note)


def _agents(store, bucket, by_action, alerts) -> None:
    guard = by_action.get("guard", [])
    health = {r["agent"]: r for r in store.select("agent_health")}
    seen: set[str] = set()
    for a in guard:
        d = a["detail"] or {}
        if d.get("action") == "suspended" and d.get("agent"):
            seen.add(d["agent"])
    for a in by_action.get("agent.suspended", []) + by_action.get("agent.reinstated", []):
        seen.add(a["subject"])
    agent_of_alert = {}
    for a in alerts.values():
        if a["kind"] == "agent_suspended":
            m = re.search(r"suspended the (\w+) agent", a["message"] or "")
            agent_of_alert[a["alert_id"]] = m.group(1) if m else "unknown"
            seen.add(agent_of_alert[a["alert_id"]])
    seen |= {name for name, r in health.items() if r["state"] == "suspended"}
    for agent in sorted(seen):
        b, row = bucket("agent_suspended", agent), health.get(agent) or {}
        b.agents[agent] = None
        b.active = row.get("state") == "suspended"
        # The row keeps no time of a suspension, only that of the last reinstatement. The log does.
        told = store.select("activity_log", {"action": "agent.suspended", "subject": agent}, order="time desc", limit=1, columns=["time"]) if b.active else []
        b.fallback = told[0]["time"] if told else row.get("updated_at") if b.active else None
        for a in [g for g in guard if (g["detail"] or {}).get("agent") == agent][-40:]:
            took = (a["detail"] or {}).get("action") == "suspended"
            if _is_case(a["subject"]):
                b.cases[a["subject"]] = None
            b.event(a["time"], "guard", a["actor"], a["action"], _say(a), a["subject"], a["activity_id"], signal=took)
        for a in by_action.get("agent.suspended", []):
            if a["subject"] == agent:
                b.event(a["time"], "activity", a["actor"], a["action"], _say(a), agent, a["activity_id"], signal=True)
        for a in by_action.get("agent.reinstated", []):
            if a["subject"] == agent:
                b.event(a["time"], "activity", a["actor"], a["action"], _say(a), agent, a["activity_id"], resolve=True)
        for a in alerts.values():
            if agent_of_alert.get(a["alert_id"]) == agent:
                _alert_event(b, a)
        reason = row.get("reason") if b.active else None
        b.title = f"The {agent} agent is suspended" if b.active else f"The {agent} agent was suspended"
        b.cause = ("An admin suspended this agent by hand; the reason is in the timeline." if reason == "suspended_by_admin" else
                   f"FRIDAY suspended the agent after repeated charter violations{f' (the last one: {_words(reason)})' if reason else ''}. "
                   "The usual cause is a prompt or platform change that makes the agent claim things outside its charter, cite evidence that does not exist, or return output that fails its schema.") + \
                  " While it is suspended, cases that need it go to a person."
        b.severity, b.why = "major", "cases that need this agent are held for a person until it is reinstated"
        b.remedies = [_remedy("reinstate_agent", [{"id": agent, "label": f"{agent} agent"}], b.active, "" if b.active else "the agent is active")]


def _stop_and_safe(store, bucket, by_action, alerts) -> None:
    stop = setting(store, "stop_switch", {}) or {}
    on, off = by_action.get("stop_switch.on", []), by_action.get("stop_switch.off", [])
    if stop.get("on") or on:
        b = bucket("stop_switch")
        b.active, b.since = bool(stop.get("on")), stop.get("at") if stop.get("on") else None
        for a in on:
            b.event(a["time"], "activity", a["actor"], a["action"], _say(a), "", a["activity_id"], signal=True)
        for a in off:
            b.event(a["time"], "activity", a["actor"], a["action"], _say(a), "", a["activity_id"], resolve=True)
        held = store.select("fixes", {"state": "approved"}, columns=["fix_id", "case_id", "title", "type", "state"]) if b.active else []
        b.fixes = {f["fix_id"]: f for f in held}
        b.title = "The stop switch is on" if b.active else "The stop switch was on"
        b.cause = (f"{stop.get('by') or 'An admin'} turned the stop switch on" + (f": \"{stop.get('reason')}\"" if stop.get("reason") else "") + ". " if b.active else "An admin turned the stop switch on. ") + \
                  "No case is investigated, reruns stop, auto mode stops and approved fixes are held. Intake keeps reading, so cases wait and nothing is lost."
        b.severity, b.why = "critical", "nothing leaves Arbiter while the stop switch is on"
        b.remedies = [_remedy("release_stop", None, b.active, "" if b.active else "the stop switch is off")]
    safe = setting(store, "safe_mode", {}) or {}
    changes = by_action.get("setting.changed", [])
    went_on = [a for a in changes if ((a["detail"] or {}).get("value") or {}).get("on")]
    safe_alerts = [a for a in alerts.values() if a["kind"] == "safe_mode"]
    if safe.get("on") or went_on or safe_alerts:
        b = bucket("safe_mode")
        b.active, b.since = bool(safe.get("on")), safe.get("at") if safe.get("on") else None
        for a in changes:
            is_on = bool(((a["detail"] or {}).get("value") or {}).get("on"))
            b.event(a["time"], "activity", a["actor"], a["action"], _say(a), "safe_mode", a["activity_id"], signal=is_on, resolve=not is_on)
        for a in safe_alerts:
            _alert_event(b, a)
        b.title = "Safe mode is on" if b.active else "Safe mode was on"
        b.cause = ((str(safe.get("reason") or "A critical health check is failing").capitalize() + ". ") if b.active else "A critical health check failed. ") + \
                  "Arbiter put itself in safe mode: reruns and outbound actions pause, intake continues. It leaves safe mode by itself once every critical check passes again."
        b.severity, b.why = "critical", "reruns and outbound actions are paused"
        b.remedies = [_remedy("run_pulse", None, b.active, "" if b.active else "safe mode is off")]


def _dependencies(store, bucket, by_action, alerts) -> None:
    """One incident per service, however many cases wait for it and however often it comes and goes."""
    away = breaker.status(store)
    mine = [a for a in alerts.values() if a["kind"] == "dependency_down"]
    for dep in sorted(set(away) | {a["subject"] for a in mine}):
        b, name = bucket("dependency_down", dep), breaker.DEPENDENCIES.get(dep, _words(dep))
        b.active, b.since = dep in away, (away.get(dep) or {}).get("since")
        for act in ("breaker.opened", "breaker.closed"):
            for a in by_action.get(act, []):
                if a["subject"] == dep:
                    b.event(a["time"], "activity", a["actor"], a["action"], _say(a), dep, a["activity_id"], signal=act == "breaker.opened", resolve=act == "breaker.closed")
        for a in mine:
            if a["subject"] == dep:
                _alert_event(b, a)
        waiting = store.select("work", {"state": "queued", "waiting_on": dep}, columns=["subject"]) if b.active else []
        for w in waiting:
            b.cases[w["subject"]] = None
        b.title = f"No answer from {name}" if b.active else f"{name[0].upper()}{name[1:]} did not answer for a while"
        b.cause = (f"Several calls in a row to {name} got no answer. " + (f"{_plural(len(waiting), 'case waits', 'cases wait')} for it. " if b.active else "") +
                   "No case is set aside for this and no attempt is used up; the work goes on by itself when the service answers.")
        b.severity, b.why = "minor", "Arbiter already holds the work that needs this service and tries again by itself"


def _records(store, bucket, by_action, alerts) -> None:
    broken = (setting(store, "reconcile.last", {}) or {}).get("broken") or {}
    mine = [a for a in alerts.values() if a["kind"] == "invariant_broken"]
    if not (broken or mine):
        return
    b = bucket("invariant_broken")
    b.active = bool(broken)
    for a in mine:
        _alert_event(b, a)
    for a in by_action.get("reconcile.repaired", []):
        b.event(a["time"], "activity", a["actor"], a["action"], _say(a), a["subject"], a["activity_id"])
    if not broken and (last := (setting(store, "reconcile.last", {}) or {}).get("at")):
        b.resolves.append(last)
    for subject in sorted({s for subjects in broken.values() for s in subjects if _is_case(s)}):      # the first 200 are shown: always the same ones
        b.cases[subject] = None
    b.title = f"Records do not agree: {_plural(len(broken), 'rule')} broken" if broken else "Records did not agree and have been put right"
    b.cause = ("The hourly check could not repair: " + "; ".join(f"{_words(k)} ({len(v)})" for k, v in sorted(broken.items())) + ". " if broken else "") + \
              "This follows a step that was cut short, or a change made to the tables from outside Arbiter."
    b.severity, b.why = "major", "a case or a send may be stuck and will not recover by itself"


def _recovery(store, bucket, by_action) -> None:
    now = setting(store, "recovery", {}) or {}
    past = by_action.get("backup.restored", [])
    if not (now or past):
        return
    b = bucket("recovery")
    todo = store.select("fixes", {"state": "check_at_target"}, columns=["fix_id", "case_id", "title", "type", "state"]) if now else []
    b.fixes = {f["fix_id"]: f for f in todo}
    b.active, b.since = bool(now) and (controls.stopped(store) or bool(todo)), now.get("at")
    for a in past:
        b.event(a["time"], "activity", a["actor"], a["action"], _say(a), a["subject"], a["activity_id"], signal=True)
    for a in by_action.get("stop_switch.off", []):
        if past and a["time"] > past[-1]["time"]:
            b.event(a["time"], "activity", a["actor"], a["action"], _say(a), "", a["activity_id"], resolve=not todo)
    lost = now.get("sent_but_no_longer_on_record") or []
    b.title = "A backup was put back and has not been checked yet" if b.active else "A backup was put back"
    b.cause = (f"Arbiter's tables are as they were at {now.get('made_at')}. {_plural(len(todo), 'approved fix', 'approved fixes')} may already have been delivered and must be checked at the target. " if now else "") + \
              ("The log since then is missing, so every draft on the approval desk may have been sent as well: look before approving. " if now.get("look_before_approving") else "") + \
              (f"{_plural(len(lost), 'fix', 'fixes')} left after the backup was made and {'is' if len(lost) == 1 else 'are'} no longer on record. " if lost else "") + \
              (f"{_plural(len(now['rolled_back']), 'fix', 'fixes')} rolled back since stay{'s' if len(now['rolled_back']) == 1 else ''} rolled back, and a reviewer decides again. " if now.get("rolled_back") else "") + \
              (f"Switched off to be safe: {', '.join(_words(k) for k in now['switched_off'])}. " if now.get("switched_off") else "") + \
              ("Roles were gone and came from the backup: check who holds one. " if "roles" in (now.get("settings_put_back") or []) else "") + \
              (f"{_plural(int(now['erased_since']), 'erasure')} made since must be made again." if now.get("erased_since") else "")
    b.severity, b.why = "critical", "Arbiter is stopped until a person has checked what was sent"


def _evaluation(store, bucket, by_action, alerts) -> None:
    latest = store.select("eval_runs", {"subject": "current"}, order="time desc", limit=1)
    failing = bool(latest) and not latest[0]["passed"]
    runs = [a for a in by_action.get("eval.run", []) if (a["detail"] or {}).get("subject") == "current"]
    mine = [a for a in alerts.values() if a["kind"] == "eval_regression"]
    if not (failing or mine or any(not (a["detail"] or {}).get("passed") for a in runs)):
        return
    b = bucket("eval_regression")
    b.active, b.fallback = failing, latest[0]["time"] if failing else None
    for a in runs:
        ok = bool((a["detail"] or {}).get("passed"))
        b.event(a["time"], "activity", a["actor"], a["action"], _say(a), a["subject"], a["activity_id"], signal=not ok, resolve=ok)
    for a in mine:
        _alert_event(b, a)
    reasons = "; ".join(latest[0]["reasons"] or []) if failing else ""
    b.title = "The evaluation of the current rules is worse than its reference" if b.active else "The evaluation of the current rules got worse"
    b.cause = (f"The latest run did not pass: {reasons}. " if reasons else "A run of the current rules did not pass. ") + \
              "Either a case that used to be decided correctly no longer is (a regression: look at the last change), or the rules decide too many labelled cases wrongly " \
              "(a standing measure: the rules need work, usually after many overturned reviews)."
    b.severity, b.why = "major", "verdicts may be worse than the last accepted run"
    b.remedies = [_remedy("rerun_evaluation", None, b.active, "" if b.active else "the latest run passed")]


def _intake(store, cfg, bucket, by_action, since) -> None:
    last_run = store.select("activity_log", {"action": "intake.run"}, columns=["activity_id", "time", "actor", "action", "subject", "detail"], order="time desc", limit=1)
    last_skip = store.select("activity_log", {"action": "intake.skipped"}, columns=["activity_id", "time", "actor", "action", "subject", "detail"], order="time desc", limit=1)
    ran, skipped = (last_run[0]["time"] if last_run else None), (last_skip[0]["time"] if last_skip else None)
    limit = None if cfg.sim else (cfg.get("slo") or {}).get("intake_age_minutes")       # the simulator has no schedule, as in core/health.py
    age = (util.now() - util.parse_ts(ran)).total_seconds() / 60 if ran else None
    skipping = bool(skipped) and (not ran or skipped > ran)
    never = not ran and not skipped
    stale = bool(limit) and age is not None and age > float(limit)
    skips = by_action.get("intake.skipped", [])
    if not (skipping or never or stale or skips):
        return
    b = bucket("intake")
    b.active = skipping or never or stale
    for a in skips[-30:]:
        b.event(a["time"], "activity", a["actor"], a["action"], _say(a), "", a["activity_id"], signal=True)
    if skips and ran and ran > skips[-1]["time"]:
        after = store.select("activity_log", {"action": "intake.run", "time": (">", skips[-1]["time"])}, columns=["activity_id", "time", "actor", "action", "subject", "detail"], order="time asc", limit=1)
        for a in after:
            b.event(a["time"], "activity", a["actor"], a["action"], _say(a), "", a["activity_id"], resolve=True)
    if skipping:
        b.since = next((a["time"] for a in skips if not ran or a["time"] > ran), skipped)
    elif stale and ran:
        b.since = util.iso(util.parse_ts(ran) + timedelta(minutes=float(limit)))
    elif never:
        oldest = store.select("activity_log", columns=["time"], order="time asc", limit=1)      # the install is at least this old
        b.fallback = oldest[0]["time"] if oldest else None
    why = ((last_skip[0]["detail"] or {}).get("skipped") or "no reason recorded") if skipping else None
    b.title = ("Intake is not reading: " + why if skipping else "Intake has never run" if never else
               f"Intake last read the sources {round(age)} minutes ago" if stale else "Intake was not reading")
    b.cause = ((f"The last intake run read nothing because {why}. " if skipping else
                "No intake run is recorded. The schedules ship paused: someone has to unpause the intake job, or run it once by hand. " if never else
                f"Intake runs every 15 minutes and the target is {limit} minutes. The intake job is paused, failing, or its warehouse is unavailable. " if stale else
                "Intake read nothing for a while and has run since. ") +
               "While intake is not reading, new complaints are not seen. Nothing already read is lost.")
    hard = never or skipping or (stale and age > 4 * float(limit))
    b.severity, b.why = ("critical", "new complaints are not being read") if hard else ("major", "intake is late")
    b.remedies = [_remedy("run_intake", None, b.active, "" if b.active else "intake has run since")]


def _targets(store, cfg, bucket, alerts) -> None:
    from core import health
    try:
        missed = [t for t in health.snapshot(store, cfg)["targets"] if t["ok"] is False]
    except Exception:           # a health reading that cannot be computed must not hide every other incident
        missed = []
    names = {t["name"]: t for t in missed}
    past = {}
    for a in alerts.values():
        if a["kind"] == "service_target":
            m = re.match(r"Service target missed: (.+?) is ", a["message"] or "")
            past.setdefault(m.group(1) if m else "unknown", []).append(a)
    # Three targets describe incidents that already exist. Their alerts join that incident instead of opening another.
    for name, kind in ((_TARGET_SET_ASIDE, "set_aside"), (_TARGET_CHECKS, "set_aside"), (_TARGET_INTAKE, "intake")):
        own = [b for b in bucket.of(kind) if b.active] or bucket.of(kind)
        if own:
            for a in past.pop(name, []):
                _alert_event(own[0], a)
            names.pop(name, None)
    for name in sorted(set(names) | set(past)):
        b, t = bucket("service_target", name), names.get(name)
        b.active = t is not None
        for a in past.get(name, []):
            _alert_event(b, a)
        unit = (t or {}).get("unit")
        b.title = f"Service target missed: {name}" if b.active else f"Service target was missed: {name}"
        reading = f"It reads {t['actual']} against a limit of {t['target']} {unit}. " if t else ""
        usual = {_TARGET_OLDEST: "The usual cause: the intake job (which also runs the workers) is paused or failing, or there are more distinct problems than the workers can clear.",
                 "Time to a verdict, 95th percentile": "The usual cause: slow reruns or a slow warehouse.",
                 "Share of investigations held for a person": "The usual cause: evidence is missing (reruns are off, or an agent is suspended) or the review threshold is high.",
                 _TARGET_PEAK: "Real volume passed the rate this deployment is sized for. Nothing breaks at once.",
                 _TARGET_SET_ASIDE: "Cases failed every retry and wait for a person.", _TARGET_CHECKS: "What changed under these benchmark questions was not checked.", _TARGET_INTAKE: "Intake has not read the sources recently."}.get(name, "")
        b.cause = reading + usual
        b.severity, b.why = ("minor", "above the design rate; nothing breaks at once") if name == _TARGET_PEAK else ("major", "a service target in the configuration is missed")
        if name == _TARGET_OLDEST:
            b.remedies = [_remedy("run_workers", None, b.active, "" if b.active else "the target is met")]


def _auto_modes(cfg, bucket, by_action, alerts) -> None:
    types = cfg.get("approval.types") or {}
    suspended = {t: p["suspended"] for t, p in types.items() if isinstance(p, dict) and p.get("suspended")}
    seen = set(suspended) | {a["subject"] for a in by_action.get("approval.auto_suspended", [])}
    type_of_alert = {}
    for a in alerts.values():
        if a["kind"] == "auto_suspended":
            m = re.match(r"Auto mode for (.+?) returned to manual", a["message"] or "")
            type_of_alert[a["alert_id"]] = m.group(1).replace(" ", "_") if m else "unknown"
            seen.add(type_of_alert[a["alert_id"]])
    for ftype in sorted(seen):
        b, s = bucket("auto_suspended", ftype), suspended.get(ftype)
        b.active, b.since = s is not None, (s or {}).get("at")
        if s and _is_case(s.get("subject")):
            b.cases[s["subject"]] = None
        for a in by_action.get("approval.auto_suspended", []):
            if a["subject"] == ftype:
                if _is_case((a["detail"] or {}).get("subject")):
                    b.cases[a["detail"]["subject"]] = None
                b.event(a["time"], "activity", a["actor"], a["action"], _say(a), ftype, a["activity_id"], signal=True)
        for a in by_action.get("approval.mode_set", []):
            if a["subject"] == ftype:
                b.event(a["time"], "activity", a["actor"], a["action"], _say(a), ftype, a["activity_id"], resolve=(a["detail"] or {}).get("mode") == "auto")
        for a in alerts.values():
            if type_of_alert.get(a["alert_id"]) == ftype:
                if _is_case(a["subject"]):
                    b.cases[a["subject"]] = None
                _alert_event(b, a)
        b.title = f"Auto mode for {_words(ftype)} returned to manual"
        b.cause = (f"{str(s.get('reason') or 'A regression or an overturned verdict').capitalize()}. " if s else "") + \
                  "One regression or one overturned verdict returns a fix type to manual approval. Every fix of this type now waits for a person. It never re-enables itself: an admin sets it back to auto by hand (Admin, Approval modes) after reading the case."
        b.severity, b.why = "minor", "Arbiter already returned this fix type to manual approval"


def _other_alerts(bucket, by_action, alerts) -> None:
    for a in alerts.values():
        if a["kind"] in _ALERT_KINDS:
            continue
        b = bucket("alert", a["kind"])
        _alert_event(b, a)
        b.active = b.active or not a["seen"]
        if _is_case(a["subject"]):
            b.cases[a["subject"]] = None
    for b in bucket.of("alert"):
        for a in by_action.get("alerts.seen", []):
            b.event(a["time"], "activity", a["actor"], a["action"], f"{a['actor']} marked {(a['detail'] or {}).get('count', 'the')} alerts as seen.", "", a["activity_id"], resolve=True)
    for b in bucket.of("alert"):
        n = sum(1 for e in b.events if e["source"] == "alert")
        name = _ALERT_TITLES.get(b.key) or _words(b.key).capitalize()
        b.title = f"{name}: {_plural(b.unseen, 'unread alert')}" if b.active else f"{name}: {_plural(n, 'alert')}, all read"
        b.cause = {"planted_missed": "A planted bad case went through without being caught. The rules or the Verifier let a known-wrong answer pass.",
                   "overturn_rate": "People are overturning more reviewed verdicts than the threshold allows. The rules need tuning (Operations, Auditor shows which rule).",
                   "undo_by_hand": "A fix was taken back, and Arbiter's connector did not undo it or nobody knows whether it did. The change may still be live at its target. "
                                   "Look there, undo it by hand, then say so on the page of the fix (I undid it by hand): that is what ends this.",
                   "audit_chain_broken": "A full check read the log again, and a line is not what was sealed. Keep the output of that job: it names every line. On the Operations page, under "
                                         "\"Is the log unchanged?\", an admin writes down how it came about. That ends this; another difference opens it again.",
                   "trust_drop": "Trust in an asset fell in the ledger, often after a table change. Open the Trust ledger for the asset."}.get(
                       b.key, "Arbiter raised an alert of this kind. It stays open until someone marks the alerts as seen.")
        b.severity, b.why = ("major", _MAJOR_ALERTS[b.key]) if b.key in _MAJOR_ALERTS else ("minor", "an alert nobody has read yet")


def _finish(b: _Bucket, people: list[dict], unseen_total: int) -> dict:
    now = util.iso()
    signals, resolves = sorted(b.signals), sorted(b.resolves)
    last_resolve = resolves[-1] if resolves else None
    last_signal = signals[-1] if signals else (b.since or b.fallback or now)
    known = [t for t in (signals[:1] + [b.since, b.fallback]) if t]
    first = min(known) if known else (people[0]["time"] if people else now)        # at the latest, when someone first wrote about it
    if b.active:
        # When the condition that holds now began: a record of it, else the first signal after the last time it was put right.
        opened = b.since or next((s for s in signals if not last_resolve or s > last_resolve), None)
        resolved_at = None
    else:
        opened = first
        resolved_at = next((r for r in resolves if r >= last_signal), None)
    ack = owner = None
    for a in people:
        d = a["detail"] or {}
        b.event(a["time"], "person", a["actor"], a["action"], _say(a), b.id, a["activity_id"])
        if (a["time"] < opened) if opened else bool(last_resolve and a["time"] <= last_resolve):
            continue            # belongs to an earlier episode of the same problem
        if a["action"] == "incident.acknowledged":
            ack, owner = a, d.get("owner") or a["actor"]
        elif a["action"] == "incident.assigned":
            owner = d.get("owner") or None
    status = "resolved" if not b.active else "acknowledged" if ack else "open"
    events = sorted(b.events, key=lambda e: e["time"])
    if b.unseen and "alerts_seen" not in [r["name"] for r in b.remedies]:
        b.remedies.append(_remedy("alerts_seen"))
        b.remedies[-1]["label"] = f"Mark all alerts as seen ({unseen_total} across Arbiter)"
    fixes = [{"fix_id": f.get("fix_id") or fid, "case_id": f.get("case_id"), "title": f.get("title") or "", "state": f.get("state") or "", "type": f.get("type") or ""} for fid, f in b.fixes.items()]
    cases = list(dict.fromkeys(list(b.cases) + [f["case_id"] for f in fixes if f["case_id"]]))
    return {"id": b.id, "kind": b.kind, "key": b.key, "title": b.title, "severity": b.severity, "severity_reason": b.why, "status": status, "active": b.active,
            "first_seen": first, "last_seen": now if b.active else last_signal, "opened_at": opened or first, "resolved_at": resolved_at,
            "owner": owner if b.active else None, "acknowledged_by": ack["actor"] if ack and b.active else None, "acknowledged_at": ack["time"] if ack and b.active else None,
            "cause": b.cause, "notes": b.notes, "runbook": RUNBOOK.get(b.kind) or RUNBOOK["alert"],
            "affected": {"cases": cases[:200], "case_count": len(cases), "fixes": fixes[:200], "fix_count": len(fixes), "agents": list(b.agents)},
            "unseen_alerts": b.unseen, "signals": len(signals), "remedies": b.remedies,
            "timeline": events[-TIMELINE_MAX:], "timeline_total": len(events)}


# ---- reads -----------------------------------------------------------------------------------------------------------
def brief(incident: dict) -> dict:
    """An incident as a row in the list: everything but the timeline and the long texts."""
    out = {k: incident[k] for k in ("id", "kind", "key", "title", "severity", "severity_reason", "status", "active", "first_seen", "last_seen", "opened_at",
                                    "resolved_at", "owner", "acknowledged_by", "acknowledged_at", "unseen_alerts", "signals", "timeline_total")}
    out["cases"], out["fixes"], out["agents"] = incident["affected"]["case_count"], incident["affected"]["fix_count"], incident["affected"]["agents"]
    out["remedies"] = [r["label"] for r in incident["remedies"] if r["available"]]
    return out


def listing(store, cfg, status: str | None = None, severity: str | None = None, page: int = 1, page_size: int = 25, days: int = LOOKBACK_DAYS) -> dict:
    """One page of incidents, open first, then by severity, newest first."""
    everything = derive(store, cfg, days)
    want_status = {s for s in (status or "").split(",") if s}
    want_sev = {s for s in (severity or "").split(",") if s}
    if "active" in want_status:
        want_status = (want_status - {"active"}) | {"open", "acknowledged"}
    if want_status - set(STATUSES) or want_sev - set(SEVERITIES):
        raise IncidentError("status is open, acknowledged, resolved or active; severity is critical, major or minor")
    rows = [i for i in everything if (not want_status or i["status"] in want_status) and (not want_sev or i["severity"] in want_sev)]
    page, page_size = max(1, int(page)), max(1, min(100, int(page_size)))
    counts = {s: sum(1 for i in everything if i["status"] == s) for s in STATUSES}
    live = [i for i in everything if i["active"]]
    return {"incidents": [brief(i) for i in rows[(page - 1) * page_size: page * page_size]], "total": len(rows), "page": page, "page_size": page_size,
            "pages": max(1, -(-len(rows) // page_size)), "counts": counts, "by_severity": {s: sum(1 for i in live if i["severity"] == s) for s in SEVERITIES},
            "worst": next((s for s in SEVERITIES if any(i["severity"] == s for i in live)), None), "window_days": max(1, min(MAX_LOOKBACK_DAYS, int(days or LOOKBACK_DAYS))),
            "severity_rules": SEVERITY_RULES}


def get(store, cfg, incident_id_: str, days: int = MAX_LOOKBACK_DAYS) -> dict | None:
    return next((i for i in derive(store, cfg, days) if i["id"] == incident_id_), None)


# ---- what people record about an incident: three kinds of entry in the append-only activity log -------------------------
def _clean(text, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def acknowledge(store, incident: dict, by: str, owner: str | None = None, note: str = "") -> None:
    """A named person takes the incident. Only an incident that still holds can be taken."""
    if not incident["active"]:
        raise IncidentError("this incident is resolved: the condition behind it no longer holds")
    if not by:
        raise IncidentError("an acknowledgement needs a named person")
    owner = _clean(owner, 120) or by
    already = incident["status"] == "acknowledged"
    if already and owner == incident["owner"] and not _clean(note, 1):
        raise IncidentError("this incident is already acknowledged by its owner")
    activity(store, by, "incident.assigned" if already else "incident.acknowledged", incident["id"],
             {"owner": owner, "note": _clean(note, 1000), "title": incident["title"], "severity": incident["severity"]})


def add_note(store, incident: dict, by: str, note: str) -> None:
    text = _clean(note, 2000)
    if len(text) < 3:
        raise IncidentError("a note needs some text")
    activity(store, by, "incident.note", incident["id"], {"note": text})


def record_remedy(store, incident: dict, by: str, remedy: dict, targets: list[str], reason: str, outcome: dict) -> None:
    activity(store, by, "incident.remedy", incident["id"], {"remedy": remedy["name"], "label": remedy["label"], "calls": remedy["calls"], "targets": targets,
                                                             "reason": _clean(reason, 1000), "outcome": outcome})
