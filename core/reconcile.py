"""The hourly check that the tables still agree with each other, and the repair where one is safe.

A step that changes several rows can be cut short. Most are finished from their intent (core/intents.py). The others
(a step written by a part that keeps no intent, a row restored from a copy) show up here, because each rule below says
what must be true of the finished data, whoever wrote it. A rule finds what breaks it and, where the right state follows
from what is on record, puts it right. It never decides anything: no verdict, no approval and no send comes from here.

Every repair is logged (`reconcile.repaired`). What is still wrong afterwards raises one `invariant_broken` alert a
day per rule and stays on the System health screen until it is gone. A rule that could not be checked, or a repair that
could not be made, because something did not answer says nothing about the records: the next run looks again.
"""
from __future__ import annotations

from datetime import timedelta

from board import cases
from board.schema import DECISIONS
from core import approvals, breaker, intents, obs, queue, util
from core.config import effective
from core.log import activity, setting
from core.platform import TRANSIENT

ACTOR = "reconciler"
SETTLED_MINUTES = 30        # younger than this, a step may still be under way
LOOK_BACK_DAYS = 7          # how far back the log is compared with what was decided and sent


class _Run:
    def __init__(self, store, cfg, platform):
        self.store, self.cfg, self.platform, self.cutoff = store, cfg, platform, util.ago(minutes=SETTLED_MINUTES)

    # Each rule yields (subject, repair). A repair is a function, or None where only a person can put it right.

    def steps_are_finished(self):
        """A step that was written down is carried out."""
        for r in self.store.select("intents", {"state": "open", "created_at": ("<", self.cutoff)}, order="created_at asc"):
            yield r["subject"], lambda r=r: intents.apply(self.store, intents.Intent(r["kind"], r["subject"], r["target_state"], r["effects"] or [], r["intent_id"]), again=True)

    def a_verdict_replaces_the_one_before(self):
        """A case has at most one verdict in force."""
        live: dict[str, list] = {}
        for v in self.store.select("verdicts", {"superseded": False}, columns=["verdict_id", "case_id", "created_at"], order="created_at asc"):
            live.setdefault(v["case_id"], []).append(v)
        for case_id, vs in live.items():
            if len(vs) > 1 and vs[-1]["created_at"] < self.cutoff:
                yield case_id, lambda vs=vs: self.store.update("verdicts", {"verdict_id": ("in", [v["verdict_id"] for v in vs[:-1]])}, {"superseded": True})

    def a_decision_is_in_the_log(self):
        """Whoever decided about a draft is in the append-only log, not only in the approvals table. An entry counts for
        the decisions before it: a draft can be sent back twice, and a click that failed was made again."""
        made = [a for a in self.store.select("approvals", {"time": (">=", util.ago(days=LOOK_BACK_DAYS))}) if a["mode"] == "manual" and a["decision"] in DECISIONS and a["time"] < self.cutoff]
        if not made:
            return
        state = {f["fix_id"]: f["state"] for f in self.store.select("fixes", {"fix_id": ("in", sorted({a["fix_id"] for a in made}))}, columns=["fix_id", "state"])}
        logged = {(a["subject"], a["action"]): a["time"] for a in self.store.select("activity_log", {"action": ("in", [f"fix.{d}" for d in DECISIONS]), "time": (">=", util.ago(days=LOOK_BACK_DAYS + 1))},
                                                                                     columns=["subject", "action", "time"], order="time asc")}
        for a in sorted(made, key=lambda a: a["time"], reverse=True):
            if logged.get((a["fix_id"], f"fix.{a['decision']}"), "") < a["time"] and state.get(a["fix_id"]) not in (None, "awaiting_approval"):
                logged[(a["fix_id"], f"fix.{a['decision']}")] = util.iso()
                yield a["fix_id"], lambda a=a: self._late(a["approver"], f"fix.{a['decision']}", a["fix_id"], {"approval_id": a["approval_id"], "decided_at": a["time"]})

    def _late(self, actor, action, subject, detail) -> None:
        entry = intents.log(actor, action, subject, {**detail, "recorded_late": True}, once=detail.get("approval_id") or "late")
        intents.EFFECTS["log"](self.store, **{k: v for k, v in entry.items() if k != "do"})

    def what_was_sent_is_on_record(self):
        """A fix that left has its entry in the log, and the recall behind a notice says it was sent."""
        sent = self.store.select("fixes", {"state": ("in", list(approvals.DONE)), "handed_off_at": (">=", util.ago(days=LOOK_BACK_DAYS))})
        sent = [f for f in sent if f["handed_off_at"] < self.cutoff]
        if not sent:
            return
        logged = {a["subject"] for a in self.store.select("activity_log", {"action": "fix.handed_off", "time": (">=", util.ago(days=LOOK_BACK_DAYS + 1))}, columns=["subject"])}
        recalls = {r["recall_id"]: r for r in self.store.select("recalls", {"state": "awaiting_signoff"})}
        for f in sent:
            if f["fix_id"] not in logged:
                yield f["fix_id"], lambda f=f: self._late("outbound", "fix.handed_off", f["fix_id"], {"type": f["type"], "target": f["target"], "ref": f["handoff_ref"], "mode": f["mode"]})
            rid = (f["undo"] or {}).get("recall_id")
            if f["type"] == "recall_notice" and rid in recalls:
                yield rid, lambda f=f, rid=rid: self.store.update("recalls", {"recall_id": rid, "state": "awaiting_signoff"},
                                                                  {"state": "notified", "signed_off_by": f["approver"], "notified_at": f["handed_off_at"]})

    def a_rollback_is_on_record(self):
        """A fix that was taken back has its entry in the log, and its case is with a reviewer."""
        taken = [f for f in self.store.select("fixes", {"state": "reverted"}) if util.ago(days=LOOK_BACK_DAYS) <= (((f["undo"] or {}).get("rollback") or {}).get("at") or "") < self.cutoff]
        logged = {a["subject"] for a in self.store.select("activity_log", {"action": "fix.rolled_back", "subject": ("in", [f["fix_id"] for f in taken])}, columns=["subject"])} if taken else set()
        for f in taken:
            if f["fix_id"] not in logged:
                yield f["fix_id"], lambda f=f: approvals.record_rollback(self.store, f, again=True)

    def every_recall_reaches_the_desk(self):
        """A recall that waits for a signature has a notice that somebody can sign."""
        from core.pipeline import settle_notices
        from core.recalls import _notice
        waiting = [r for r in self.store.select("recalls", {"state": "awaiting_signoff"}) if r["created_at"] < self.cutoff]
        if not waiting:
            return
        notices: dict[str, list] = {}
        for f in self.store.select("fixes", {"type": "recall_notice", "case_id": ("in", sorted({r["case_id"] for r in waiting}))}):
            notices.setdefault((f["undo"] or {}).get("recall_id") or f["handoff_ref"], []).append(f)
        held = {w["subject"] for w in self.store.select("work", {"state": "leased"}, columns=["subject"])}
        for r in waiting:
            have = notices.get(r["recall_id"], [])
            if r["case_id"] in held:
                continue
            if not have:
                case, turn = self.store.get("cases", r["case_id"]), self.store.get("turns", r["turn_id"]) or {}
                yield r["recall_id"], lambda r=r, case=case, turn=turn: _notice(self.store, self.cfg, self.platform, case, r, turn.get("question") or "")
            elif all(f["state"] == "drafted" for f in have):
                for spare in have[1:]:          # two drafts for one recall: nobody has seen either, one is enough
                    self.store.delete("fixes", {"fix_id": spare["fix_id"], "state": "drafted"})
                yield r["recall_id"], lambda r=r: settle_notices(self.store, self.cfg, self.platform, r["case_id"])
            else:
                for spare in [f for f in have if f["state"] == "drafted" and not (f["undo"] or {}).get("recall_id")]:
                    yield r["recall_id"], lambda s=spare: self.store.delete("fixes", {"fix_id": s["fix_id"], "state": "drafted"})

    def a_fix_that_did_not_help_reopens_its_case(self):
        failed = [f for f in self.store.select("fixes", {"state": "confirmed"}) if (f["watch_result"] or {}).get("helped") is False]
        back = {c["case_id"]: c for c in self.store.select("cases", {"case_id": ("in", sorted({f["case_id"] for f in failed}))})} if failed else {}
        for f in failed:
            c = back.get(f["case_id"])
            if c and c["state"] in ("close", "learn") and (c["reopened_at"] or "") < (f["handed_off_at"] or "") and not self._reopened_since(c, f):
                yield c["case_id"], lambda c=c, f=f: cases.reopen(self.store, c, "the fix did not raise satisfaction", ACTOR, {"fix_id": f["fix_id"], **f["watch_result"]}, by_fix=f["fix_id"])

    def _reopened_since(self, c, f) -> bool:
        return any(a["time"] > (f["watch_until"] or f["handed_off_at"]) for a in self.store.select("activity_log", {"action": "case.reopened", "subject": c["case_id"]}, columns=["time"]))

    def cases_move_on(self):
        """A case that nobody is working has nothing left that it could do by itself."""
        waiting = [c for c in self.store.select("cases", {"state": ("in", ["open", "enrich", "investigate", "verdict", "act", "prove", "close"])},
                                                columns=["case_id", "state", "updated_at", "planted"]) if (c["updated_at"] or "") < self.cutoff and not (c["planted"] and c["state"] == "close")]
        if not waiting:
            return
        ids = [c["case_id"] for c in waiting]
        work = {w["subject"]: w for w in self.store.select("work", {"subject": ("in", ids)}, columns=["subject", "state", "seen"])}
        fixes: dict[str, list] = {}
        for f in self.store.select("fixes", {"case_id": ("in", ids)}, columns=["case_id", "fix_id", "type", "state", "created_at", "watch_result"]):
            fixes.setdefault(f["case_id"], []).append(f)
        for c in waiting:
            w = work.get(c["case_id"])
            if w is None or w["state"] != "done" or w["seen"] != f"{c['state']}@{c['updated_at']}":
                continue            # queued, being worked, set aside, or about to be queued again
            if c["state"] == "prove" and not self._could_move(c, fixes.get(c["case_id"], [])):
                continue            # it waits for a person, or for outbound to be switched on
            yield c["case_id"], lambda c=c: approvals.nudge(self.store, c["case_id"])

    def _could_move(self, c, fixes) -> bool:
        now = [f for f in fixes if f["type"] not in ("follow_up", "recall_notice", "reply") and f["state"] != "reverted" and (f["watch_result"] or {}).get("helped") is not False]
        replies = [f for f in fixes if f["type"] == "reply"]
        return (any(f["state"] in ("rejected", "drafted", "proving") for f in now)
                or (all(f["state"] in approvals.DONE for f in now) and (any(f["state"] == "drafted" for f in replies) or all(f["state"] in approvals.TERMINAL for f in replies))))

    def open_cases_can_be_joined(self):
        """Clusters follow their cases: an open case has one, a closed one is no longer joined."""
        closed = {c["case_id"] for c in self.store.select("clusters", {"open": True}, columns=["case_id"])}
        if closed:
            for c in self.store.select("cases", {"case_id": ("in", sorted(closed)), "state": ("in", list(cases.TERMINAL))}, columns=["case_id", "updated_at"]):
                if c["updated_at"] < self.cutoff:
                    yield c["case_id"], lambda c=c: self.store.update("clusters", {"case_id": c["case_id"]}, {"open": False, "updated_at": util.iso()})
        if not self.cfg.flag("clustering"):
            return
        fresh = [c for c in self.store.select("cases", {"opened_at": (">=", util.ago(hours=48)), "planted": False}) if c["state"] not in cases.TERMINAL and c["opened_at"] < self.cutoff]
        have = {c["case_id"] for c in self.store.select("clusters", {"case_id": ("in", [c["case_id"] for c in fresh])}, columns=["case_id"])} if fresh else set()
        for c in fresh:
            if c["case_id"] not in have and cases.wants_cluster(self.store, c):
                yield c["case_id"], lambda c=c: cases.start_cluster(self.store, self.cfg, c)

    def nothing_waits_for_a_service_that_answers(self):
        n = self.store.count("work", {"state": "queued", "waiting_on": ("!=", None)})
        out = queue.out(self.store, self.cfg) if n else set()
        for w in self.store.select("work", {"state": "queued", "waiting_on": ("!=", None)}, columns=["subject", "waiting_on"]) if n else []:
            if w["waiting_on"] not in out:
                yield w["subject"], lambda w=w: queue.release(self.store, w["waiting_on"])

    def no_send_is_left_undecided(self):
        """A send is settled within the hour: delivered, tried again, or handed to a person to look up."""
        for f in self.store.select("fixes", {"state": "sending"}, columns=["fix_id", "undo"]):
            since = (f["undo"] or {}).get("sending_since")
            if since and since < util.ago(minutes=60):
                yield f["fix_id"], None


RULES = ["steps_are_finished", "a_verdict_replaces_the_one_before", "a_decision_is_in_the_log", "what_was_sent_is_on_record", "a_rollback_is_on_record", "every_recall_reaches_the_desk",
         "a_fix_that_did_not_help_reopens_its_case", "cases_move_on", "open_cases_can_be_joined", "nothing_waits_for_a_service_that_answers", "no_send_is_left_undecided"]


def run(store, cfg, platform) -> dict:
    """Check every rule, repair what can be repaired, and report both."""
    cfg = effective(cfg, store)
    breaker.use(store, cfg)
    repaired: dict[str, list] = {}
    broken: dict[str, list] = {}
    unchecked: set[str] = set()
    this = _Run(store, cfg, platform)
    for name in RULES:
        found = []
        try:
            found = list(getattr(this, name)())
        except TRANSIENT as exc:
            obs.failure(exc)
            unchecked.add(name)
        except Exception as exc:            # one rule that cannot be checked must not hide the others
            broken.setdefault(name, []).append(obs.failure(exc))
        for subject, repair in found:
            try:
                if repair is None:
                    raise LookupError("only a person can settle this")
                repair()
                repaired.setdefault(name, []).append(subject)
            except TRANSIENT as exc:
                obs.failure(exc)
                unchecked.add(name)
            except Exception as exc:
                if repair is not None:
                    obs.failure(exc)
                broken.setdefault(name, []).append(subject)
    for name, subjects in repaired.items():
        activity(store, ACTOR, "reconcile.repaired", name, {"subjects": subjects[:50], "count": len(subjects)})
    last = setting(store, "reconcile.last", {}) or {}
    for name in unchecked - set(broken):        # what was wrong an hour ago is not put right by failing to look
        if (last.get("broken") or {}).get(name):
            broken[name] = last["broken"][name]
    today, told = util.iso()[:10], {k: v for k, v in (last.get("told") or {}).items() if k in broken}
    for name, subjects in broken.items():
        if told.get(name) != today:
            approvals.alert(store, "invariant_broken", f"The records do not agree and could not be put right by themselves: {name.replace('_', ' ')} ({len(subjects)}).", subjects[0])
            told[name] = today
    out = {"at": util.iso(), "repaired": {k: len(v) for k, v in repaired.items()}, "broken": {k: v[:20] for k, v in broken.items()}, "unchecked": sorted(unchecked)}
    store.update_setting("reconcile.last", lambda _: {**out, "told": told}, ACTOR)
    return out


def overdue(store) -> bool:
    """Whether the check itself has stopped running."""
    at = (setting(store, "reconcile.last", {}) or {}).get("at")
    return bool(at) and at < util.iso(util.now() - timedelta(hours=3))
