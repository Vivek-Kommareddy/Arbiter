"""The case lifecycle: nine states, one fixed order.

Agents run as steps in a set order, not as a free conversation. Every step is
logged, repeatable and easy to stop. `advance` moves one case as far as it can
go and returns where it stopped; it stops wherever a person is needed.

A step may be cut short at any statement. What it had decided is on record
(core/intents.py) and the next worker finishes that first; what it had not is
simply done again. An outage puts the case back in the queue untouched.
"""
from __future__ import annotations

import json

from agents.base import Ctx
from agents.steward import agent as steward
from board import messages
from board.cases import clear_written, last_written, priority, set_state
from board.schema import SUB_CAUSES, active_sub_causes
from core import approvals, breaker, controls, fixes as fixlib, intents, obs, recalls, truth, util
from core.config import effective
from core.log import activity, setting
from core.platform import TRANSIENT, LostLease, asked
from core.store import StoreUnavailable, WriteConflict
from core.review import review, second_look  # noqa: F401  (a person's part of the lifecycle; called as pipeline.review)
from rules import engine, precedents

ACTOR = "pipeline"


def advance(store, cfg, platform, case_id: str, max_steps: int = 12, beat=None, mark: dict | None = None) -> str:
    """Move a case as far as it can go. `beat` is called before each step: it proves, once in a while, that the lease
    still holds, or raises if the case is no longer this worker's, so a worker presumed dead writes nothing more."""
    for _ in range(max_steps):
        if beat:
            beat()
        cfg = effective(cfg, store)      # switches, budgets and thresholds are read again at every step
        case = store.get("cases", case_id)
        if mark is not None:
            # What this worker had seen when it began its last step. Anything that changes the case after this
            # read, by anyone, makes the recorded version stale, and the case is then worked once more.
            mark["seen"] = f"{case['state']}@{case['updated_at']}"
        step = STEPS.get(case["state"])
        if step is None or controls.stopped(store):
            if step is not None and mark is not None:
                mark["seen"] = ""        # stopped with work left: nothing was seen through, so it is queued again
            return case["state"]
        clear_written(case_id)
        with obs.span(store, case["state"], case_id=case_id):
            more = step(store, cfg, platform, case)
        if not more:
            if mark is not None and last_written(case_id):
                # The step moved the case itself and stopped. The version to record is exactly the one it wrote,
                # never a later read: a decision that lands right after must still look new.
                mark["seen"] = last_written(case_id)
            return store.get("cases", case_id)["state"]
    return store.get("cases", case_id)["state"]


def _open(store, cfg, platform, case) -> bool:
    set_state(store, case["case_id"], "enrich", ACTOR, was=case["state"])
    return True


def _enrich(store, cfg, platform, case) -> bool:
    """Attach the earlier similar cases and, where the platform can say, the domain and owner."""
    turn = store.get("turns", case["turn_id"]) or {}
    context = platform.describe(asked(store, platform, turn).question)
    related = [c["case_id"] for c in store.select("cases", {"pattern_key": case["pattern_key"]}) if c["case_id"] != case["case_id"]][:5]
    more = {"related_cases": related}
    if context.domain:
        more["domain"] = context.domain
    if context.owner:
        more["owner"] = context.owner
    if context.metric:              # the key a ruling about a metric is looked up by (rules/precedents.py)
        more["metric"] = context.metric
    set_state(store, case["case_id"], "investigate", ACTOR, was=case["state"], **more)
    return True


FINE = ("ok", "success", "succeeded", "completed")
THE_SAME = 0.005      # two figures this close are one figure: the wrong one of before, given again


def _again(store, turn: dict, case: dict, other: dict) -> bool:
    """Did this answer go wrong the way the other case was ruled on? The question alone does not say so: Genie One may have answered it
    right this time, or wrong in a new way. So the answer has to state the very figure that was found wrong, or has to have failed the same way."""
    from agents.verifier import reading
    was = store.get("turns", other["turn_id"]) or {}
    status, before = turn.get("status") or "ok", was.get("status") or "ok"
    if status not in FINE or before not in FINE:
        return status == before and turn.get("error") == was.get("error")
    wrong = [r["answer_value"] for r in store.select("reruns", {"case_id": other["case_id"], "pattern_key": case["pattern_key"], "judge": "fail"})]
    if case["pattern_key"] == other["pattern_key"]:
        wrong += [f["value"].get("answer_value") for f in store.select("findings", {"case_id": other["case_id"], "claim": "answer_incorrect"})]
    said = reading.read(turn.get("answer"), turn.get("question") or "", case.get("metric")).value
    return any(util.same_number(said, w, THE_SAME) for w in wrong)


def covering_case(store, case) -> dict | None:
    """A case whose shipped fix covers this answer: the same question, asked before that fix left, gone wrong in the same way, and wrong
    for this person too. The same words ask for another figure on another day ("last month"), so the one that was wrong then may be right
    now: the checker has to have found this very answer wrong (`_check_first`). One that failed needs no such check."""
    other, turn = _candidate(store, case), store.get("turns", case["turn_id"]) or {}
    if other is None or (turn.get("status") or "ok") not in FINE:
        return other
    checked = store.select("findings", {"case_id": case["case_id"], "claim": "answer_incorrect"}, columns=["evidence"])
    return other if any(isinstance(e, dict) and e.get("table") == "turns" and e.get("id") == case["turn_id"] for f in checked for e in f["evidence"] or []) else None


def _check_first(store, cfg, platform, case) -> None:
    """Where a known fix looks as if it covered this case, the Verifier reads the answer before anything is settled: as of when this person
    asked. Without an answer from it nothing is taken over, and the case is investigated like any other."""
    from agents.friday import agent as friday
    ctx, who = Ctx(store, cfg, platform, case), "verifier"
    if case["planted"] or _candidate(store, case) is None or ctx.failed_turn() or controls.halted(store) or store.count("agent_health", {"agent": who, "state": ("!=", "active")}):
        return
    try:
        friday.inspect(store, case["case_id"], who, friday.ROSTER[who].execute(ctx))
    except (*TRANSIENT, LostLease, WriteConflict):
        raise
    except Exception:       # the investigation runs it again, and deals with one that falls over
        store.delete("findings", {"case_id": case["case_id"], "agent": who})


def _candidate(store, case) -> dict | None:
    """A case whose shipped fix may cover this answer, by the question, the time and the figure or the failure."""
    turn = store.get("turns", case["turn_id"]) or {}
    for fix in store.select("fixes"):
        if fix["state"] not in approvals.DONE or fix["type"] not in steward.PROVABLE or fix["case_id"] == case["case_id"]:
            continue
        if not fix["handed_off_at"] or (turn.get("time") or "") >= fix["handed_off_at"]:
            continue
        other = store.get("cases", fix["case_id"])
        keys = {other["pattern_key"]}
        for f in store.select("findings", {"case_id": other["case_id"], "claim": "failure_region"}):
            keys.update(f["value"].get("failing_keys") or [])
        if case["pattern_key"] in keys and _again(store, turn, case, other):
            return other
    return None


def _investigate(store, cfg, platform, case) -> bool:
    """FRIDAY runs the investigation: it plans, dispatches the agents, checks them and keeps the board."""
    if case["reopened"]:        # the watch reopened it: from here on, what was drafted before is history
        failed = [f for f in store.select("fixes", {"case_id": case["case_id"], "state": "confirmed"}) if (f["watch_result"] or {}).get("helped") is False and (f["handed_off_at"] or "") > (case["reopened_at"] or "")]
        if failed:
            store.update("cases", {"case_id": case["case_id"]}, {"reopened_at": case["updated_at"], "reopened_by_fix": failed[-1]["fix_id"]})
        about = {e.get("id") for f in store.select("findings", {"case_id": case["case_id"]}, columns=["evidence"]) for e in f["evidence"] or [] if isinstance(e, dict) and e.get("table") == "turns"}
        if about and case["turn_id"] not in about:      # what was found about somebody else's answer is no evidence about this one, not even where a known fix settles it
            store.delete("findings", {"case_id": case["case_id"]})
    _check_first(store, cfg, platform, case)
    from agents.friday import agent as friday
    result = friday.supervise(store, cfg, platform, case)
    known = result["known"]
    more = {"note": f"known pattern: already fixed under {known['case_id']}", "related_cases": [known["case_id"]]} if known else {}
    set_state(store, case["case_id"], "verdict", ACTOR, was=case["state"], **more)
    return True


def _verdict(store, cfg, platform, case) -> bool:
    ctx = Ctx(store, cfg, platform, case)
    findings = ctx.findings()
    v = engine.decide(findings, engine.active_rules(store), precedents=precedents.for_case(store, case), review_threshold=cfg.threshold("review_confidence"))
    if (case["note"] or "").startswith("known pattern") and case["related_cases"]:
        # The same failure was already ruled on and fixed. This answer was given before the fix shipped.
        earlier = approvals.current_verdict(store, case["related_cases"][0])
        if earlier:
            v = {"verdict": earlier["verdict"], "sub_cause": earlier["sub_cause"], "confidence": min(earlier["confidence"], 0.9),
                 "rule": "known_pattern", "rules_version": v["rules_version"], "precedents": v["precedents"],
                 "support": {"for": ["shipped_fix"], "against": []}, "needs_review": False, "review_reasons": []}
    from agents.friday import agent as friday
    held = friday.must_review(store, case["case_id"])
    if held and v["rule"] != "known_pattern":
        v = {**v, "needs_review": True, "support": {**(v.get("support") or {}), "held_by": held}, "review_reasons": held + v["review_reasons"]}
    extra = [r for r in (setting(store, "rules.always_review", []) or []) if r == v["rule"]]
    if extra:                                    # an approved proposal put this rule under standing review
        v = {**v, "needs_review": True, "review_reasons": v["review_reasons"] + ["always_review"]}
    if v["sub_cause"] and v["sub_cause"] not in active_sub_causes(store):      # a cause no admin has approved yet is never acted on alone
        v = {**v, "needs_review": True, "review_reasons": v["review_reasons"] + ["sub_cause_not_approved"]}
    vid, issue = _issue(store, case, v)
    board = {f["claim"]: f["value"] for f in findings}
    reach, tier = 0, int((board.get("impact") or {}).get("tier") or 0)          # how far it reaches is mapped once the verdict stands (`_reach`)
    more = {"cause": v["verdict"], "sub_cause": v["sub_cause"], "confidence": v["confidence"], "reach": reach, "impact": tier,
            "priority": priority(v["verdict"], reach, tier, len(case["turn_ids"] or [])),
            "assets": sorted(set((case["assets"] or []) + [c["asset"] for c in v.get("contributing") or [] if c.get("asset")]))}
    if case["planted"]:
        caught = "answer_incorrect" in board or v["verdict"] in ("ai_wrong", "data_wrong")
        set_state(store, case["case_id"], "close", ACTOR, was=case["state"], before=issue, note="planted test: " + ("caught" if caught else "MISSED"),
                  after=[intents.log("auditor", "planted.caught" if caught else "planted.missed", case["case_id"], {"verdict": v["verdict"]})]
                  + ([] if caught else [intents.alert("planted_missed", "A planted bad case was not caught. Check the rules and the Verifier.", case["case_id"])]), **more)
        return False
    if v["needs_review"]:
        if v["verdict"] == "unresolved" and engine.follow_up_would_decide(findings):
            asked = [f for f in store.select("fixes", {"case_id": case["case_id"], "type": "follow_up"}) if f["state"] not in ("rejected", "failed", "reverted")]
            ready = [f for f in asked if f["state"] == "drafted"] or ([] if asked else [steward.draft_follow_up(ctx)])     # a retried step asks once
            if ready:
                if issue:       # the desk shows the verdict beside the question
                    issue = intents.run(store, "verdict.issue", case["case_id"], None, issue) and []
                approvals.submit(store, cfg, platform, ready[0]["fix_id"])
        set_state(store, case["case_id"], "review", ACTOR, was=case["state"], before=issue, **more)
        return False
    set_state(store, case["case_id"], "act", ACTOR, was=case["state"], before=issue, **more)
    return True


def _issue(store, case, v, reviewer=None, outcome=None, reason=None) -> tuple[str, list]:
    """A verdict as effects: the new row, the older ones closed by name, and the log entry. Returns (verdict_id, effects)."""
    vid, live = util.new_id("vdt"), store.select("verdicts", {"case_id": case["case_id"], "superseded": False})
    row = {"verdict_id": vid, "case_id": case["case_id"], "verdict": v["verdict"], "sub_cause": v.get("sub_cause"),
           "confidence": v["confidence"], "rule": v["rule"], "rules_version": v.get("rules_version"),
           "precedents": v.get("precedents") or [], "support": v.get("support") or {}, "reviewer": reviewer,
           "review_outcome": outcome, "review_reason": reason, "superseded": False, "created_at": util.iso(),
           "reviewed_at": util.iso() if reviewer else None, "contributing": v.get("contributing") or [], "basis": v.get("basis"),
           "skipped_review": v.get("needs_review") is False, "review_reasons": v.get("review_reasons") or []}
    said = [k for k in row if k not in ("verdict_id", "created_at", "reviewed_at")]
    for old in live:        # an attempt at this step was cut short after it had issued this very verdict: it is on record already
        if not reviewer and old["created_at"] >= (case["reopened_at"] or "") and json.loads(json.dumps([row[k] for k in said], default=str)) == [old[k] for k in said]:
            return old["verdict_id"], []
    effects = [{"do": "insert", "table": "verdicts", "row": row}]
    if live:                # by id: finished late, this must not close a verdict a person has given since
        effects.append({"do": "update", "table": "verdicts", "where": {"verdict_id": ["in", [o["verdict_id"] for o in live]]}, "values": {"superseded": True}})
    return vid, effects + [intents.log(reviewer or "rules", "verdict.issued", case["case_id"], {"verdict": v["verdict"], "sub_cause": v.get("sub_cause"), "confidence": v["confidence"], "rule": v["rule"]})]


def _write_verdict(store, case, v, reviewer=None, outcome=None, reason=None) -> str:
    intents.replay(store, case["case_id"])       # an earlier try at this decision that was cut short comes first
    vid, effects = _issue(store, case, v, reviewer, outcome, reason)
    if effects:
        intents.run(store, "verdict.issue", case["case_id"], None, effects)
    return vid


def current_fixes(store, case_id: str, case: dict | None = None) -> list[dict]:
    """The fixes this case is working with now. A case reopens because what was sent before did not hold, so
    everything drafted before the last reopening is history: it neither blocks a new draft nor closes the case.
    So is a fix whose watch found that it did not help, even where the reopening itself was cut short."""
    since = (case or store.get("cases", case_id) or {}).get("reopened_at") or ""
    return [f for f in store.select("fixes", {"case_id": case_id}, order="created_at asc")
            if f["type"] not in ("follow_up", "recall_notice") and f["created_at"] >= since and (f["watch_result"] or {}).get("helped") is not False]


def _causes(verdict: dict) -> list[str]:
    """Every cause the evidence carries, the headline first, each once."""
    own = verdict.get("sub_cause") or verdict["verdict"]
    return list(dict.fromkeys([own] + [str(c["cause"]).split(":")[-1] for c in verdict.get("contributing") or [] if c.get("cause")]))


def _reach(store, cfg, platform, case) -> dict:
    """The verdict is settled: map how far the fault reaches, where that is worth it, before the fix is drafted. Returns the case as it now stands."""
    from agents.friday import agent as friday
    verdict = approvals.current_verdict(store, case["case_id"])
    with messages.buffered(store, case["case_id"], start=store.count("messages", {"case_id": case["case_id"]})):
        region = friday.map_reach(store, cfg, platform, case, verdict)
    if region:
        reach = int(region.get("failed") or 0)
        more = {"reach": reach, "priority": priority(verdict["verdict"], reach, int(case["impact"] or 0), len(case["turn_ids"] or [])),
                "assets": sorted({*(case["assets"] or []), *(region.get("assets") or [])})}
        store.update("cases", {"case_id": case["case_id"]}, more)
        case = {**case, **more}
    return case


def _act(store, cfg, platform, case) -> bool:
    case = _reach(store, cfg, platform, case)
    ctx = Ctx(store, cfg, platform, case)
    fixes = current_fixes(store, case["case_id"], case)
    live = [f for f in fixes if f["state"] not in ("rejected", "reverted")]
    rolled_back = any(f["state"] == "reverted" for f in fixes) and not [f for f in live if f["type"] not in steward.REPLY_TYPES]
    if rolled_back:
        # The fix was sent, made things worse and was rolled back, and a reviewer has confirmed the verdict. The
        # problem is still there: draft again. A reply that was waiting for the old fix is withdrawn with it.
        for f in live:
            if f["state"] in ("drafted", "awaiting_approval"):      # never one that is approved, being sent or sent
                store.update("fixes", {"fix_id": f["fix_id"], "state": f["state"]}, {"state": "rejected", "reason": "withdrawn: the fix it announced was rolled back"})
        live = []
    more, after = {}, []
    verdict = approvals.current_verdict(store, case["case_id"])
    reply_only = (case["note"] or "").startswith("known pattern")
    if not live:
        live = steward.draft(ctx, verdict, reply_only=reply_only)       # `verdict` carries every contributing cause: one draft each
    if verdict and not reply_only:         # looked at again when an earlier try was cut short after the drafts were made
        causes, named = _causes(verdict), {str(f["cause"]).split(":")[-1] for f in live if f.get("cause")}
        left = [c for c in causes if c not in named] if named else causes[1:]
        note = "also found, with no fix drafted: " + ", ".join(c.replace("_", " ") for c in left)
        if left and case["note"] != note:         # never dropped in silence: the approver and the case page see what has no draft
            more["note"] = note
            after = [intents.log(ACTOR, "fix.cause_without_draft", case["case_id"], {"causes": left})]
    mine = [f for f in live if f["type"] not in steward.REPLY_TYPES and f["state"] == "drafted" and not any(s in f["draft"] for s in ("\n\nTried before: ", "\n\nThis has been reported "))]
    before = approvals.did_not_hold(store, case["case_id"]) if mine and case["reopened"] else []
    if before:      # the approver must see that this has been tried
        for f in mine:
            if said := _tried(f, before):
                store.update("fixes", {"fix_id": f["fix_id"]}, {"draft": f"{f['draft']}\n\n{said}"})
        sent = before[-1]["handed_off_at"][:10]
        after.append(intents.log(ACTOR, "fix.did_not_hold", case["case_id"], {"fixes": [f["fix_id"] for f in before], "last_sent": sent}))
    set_state(store, case["case_id"], "prove", ACTOR, was=case["state"], after=after, **more)
    return True


def _tried(fix: dict, before: list[dict]) -> str:
    """What was sent earlier for a case that came back. Only a change to what Genie One reads was tried and did not hold; an
    incident, a request or a brief told somebody something, and says how often."""
    if fix["type"] not in truth.CORRECTIONS:
        return truth.compose([("reported_once", "reported_often")], {"before": [f for f in before if f["type"] == fix["type"]]})
    before = [f for f in before if f["type"] in truth.CORRECTIONS]
    if not before:
        return ""
    one, back = len(before) == 1, sum(f["state"] == "reverted" for f in before)
    taken = "" if not back else " It was taken back." if one else " All of them were taken back." if back == len(before) else f" Of these, {back} {'was' if back == 1 else 'were'} taken back."
    look = "" if back == len(before) else " Check that the earlier change is still in place before approving this one."
    return f"{truth.compose([('tried_once', 'tried_often')], {'before': before})}{taken} The same question failed again afterwards.{look}"


def _prove(store, cfg, platform, case) -> bool:
    """Prove each behaviour-changing fix, then let the drafts wait at the approval desk."""
    ctx = Ctx(store, cfg, platform, case)
    verdict = approvals.current_verdict(store, case["case_id"])
    all_fixes = [f for f in current_fixes(store, case["case_id"], case) if f["state"] != "reverted"]
    primaries = [f for f in all_fixes if f["type"] not in steward.REPLY_TYPES or f["type"] == "explanation"]
    replies = [f for f in all_fixes if f["type"] == "reply"]
    for fix in primaries:
        if fix["state"] == "proving":
            # Only the worker holding this case can be proving its fixes, and that is this worker. So a fix found
            # in `proving` was left by an attempt that died. Start its proof again.
            store.update("fixes", {"fix_id": fix["fix_id"], "state": "proving"}, {"state": "drafted", "proof": None})
            fix = store.get("fixes", fix["fix_id"])
        if fix["state"] == "drafted":
            if approvals.type_policy(cfg, fix["type"]).get("needs_proof") and not fix.get("proof"):
                cause = str(fix.get("cause") or "").split(":")[-1]          # with several causes, each fix is proved against its own
                fixlib.prove(ctx, fix, {**verdict, "sub_cause": cause} if cause in SUB_CAUSES else verdict)
            approvals.submit(store, cfg, platform, fix["fix_id"])
    primaries = [store.get("fixes", f["fix_id"]) for f in primaries]
    if any(f["state"] == "rejected" for f in primaries):
        set_state(store, case["case_id"], "review", ACTOR, was=case["state"], note="a drafted fix was rejected at the approval desk")
        return False
    if all(f["state"] in approvals.DONE for f in primaries):
        for r in replies:
            if r["state"] == "drafted":
                approvals.submit(store, cfg, platform, steward.refresh(store, r)["fix_id"])   # the reply waits until the fix has shipped, and says what was really sent
        replies = [store.get("fixes", r["fix_id"]) for r in replies]
        if all(r["state"] in approvals.TERMINAL for r in replies):
            set_state(store, case["case_id"], "close", ACTOR, was=case["state"])
            return True
    return False   # waiting at the approval desk, or for outbound to be switched on


def _close(store, cfg, platform, case) -> bool:
    if case["planted"]:
        return False
    if case["cause"] in ("ai_wrong", "data_wrong"):
        settle_notices(store, cfg, platform, case["case_id"])
        recalls.sweep(store, cfg, platform, case)
    # Learn first, then mark the case learned: an attempt that dies in between repeats the learning (which
    # only strengthens what is already recorded) instead of skipping it for good.
    learned = _learn(store, cfg, platform, case)
    set_state(store, case["case_id"], "learn", ACTOR, was=case["state"], after=learned, closed_at=case["closed_at"] or util.iso())
    return False


def settle_notices(store, cfg, platform, case_id: str) -> int:
    """Recall notices that were drafted and never reached the approval desk, because the sweep was cut short."""
    n = 0
    for f in store.select("fixes", {"case_id": case_id, "type": "recall_notice", "state": "drafted"}):
        if not (f["undo"] or {}).get("recall_id") and f["handoff_ref"]:         # the draft carries its recall here until it is linked
            store.update("fixes", {"fix_id": f["fix_id"], "state": "drafted"}, {"undo": {"recall_id": f["handoff_ref"]}, "handoff_ref": None})
        approvals.submit(store, cfg, platform, f["fix_id"])
        n += 1
    return n


def _learn(store, cfg, platform, case) -> list[dict]:
    """The case becomes a precedent, a benchmark item, a memory pattern and a ledger entry. Returns the log entry as an effect."""
    verdict = approvals.current_verdict(store, case["case_id"])
    if not verdict:
        return []
    shipped = [f for f in store.select("fixes", {"case_id": case["case_id"]}) if f["state"] in approvals.DONE and f["type"] not in ("reply", "follow_up", "recall_notice")]     # a notice tells people about the decision, it is not part of it
    decision = "; ".join(f"{f['type'].replace('_', ' ')} → {f['target']}" for f in shipped) or "no fix shipped"
    precedents.record(store, case, verdict, decision)
    found = store.select("findings", {"case_id": case["case_id"], "claim": ("in", ["answer_incorrect", *truth.DOUBTS])})
    if verdict["verdict"] == "ai_wrong" and verdict["rule"] != "known_pattern" and not truth.doubt({"findings": found}):        # a figure that is itself in doubt would be taught as the right answer, and for a known pattern nobody looked at the tables behind it
        for f in [f for f in found if f["claim"] == "answer_incorrect"]:
            from core import benchmark
            turn = store.get("turns", case["turn_id"])
            if turn:
                benchmark.add(store, asked(store, platform, turn).question, f["value"]["verified_value"], "correction", case["assets"])
    return [intents.log("librarian", "case.learned", case["case_id"], {"verdict": verdict["verdict"], "decision": decision})]


STEPS = {"open": _open, "enrich": _enrich, "investigate": _investigate, "verdict": _verdict, "act": _act, "prove": _prove, "close": _close}


# Which dependency each platform call needs. Sending is not here: a send that failed is settled at the approval desk.
NEEDS = {"ask": "genie_one", "verify": "verifier", "recompute": "verifier", "value_as_of": "verifier", "certified_route": "ontology", "definitions": "ontology",
         "describe": "ontology", "resolve": "ontology", "complete": "models", "investigate": "genie_code", "join_max_rows": "table_health", "asset_health": "table_health",
         "history": "table_health", "lineage": "table_health", "visibility": "table_health"}


class Held:
    """The platform as seen by the worker holding a case: every call first checks the case is still its own, and that
    what it is about to call is not being left alone (core/breaker.py).

    One step can make many slow calls (a proof asks Genie a hundred times). Checking only between steps let a
    step outlast its lease, a second worker start the same step, and the first one write over it."""

    def __init__(self, platform, beat):
        object.__setattr__(self, "_platform", platform)
        object.__setattr__(self, "_beat", beat)

    def __getattr__(self, name):
        target = getattr(self._platform, name)
        if not callable(target) or name.startswith("_"):
            return target
        needs = NEEDS.get(name)

        def call(*args, **kwargs):
            self._beat()
            if needs is None:
                return target(*args, **kwargs)
            if not breaker.allow(needs):
                raise breaker.Open(needs)
            told = breaker.recorded(needs)              # an adapter that reports its own calls is not counted twice
            try:
                out = target(*args, **kwargs)
            except StoreUnavailable:
                raise                                   # Arbiter's own tables, not the dependency
            except TRANSIENT as exc:
                if breaker.recorded(needs) == told:
                    breaker.record(needs, False)
                exc.dependency = getattr(exc, "dependency", None) or needs
                raise
            except LostLease:
                raise
            except Exception:
                if breaker.recorded(needs) == told:
                    breaker.record(needs, True)         # it answered, with an error
                raise
            if breaker.recorded(needs) == told:
                breaker.record(needs, True)
            return out
        return call

    def __setattr__(self, name, value):
        setattr(self._platform, name, value)


def _handle(store, cfg, platform, item) -> tuple[str, str]:
    from core import queue
    breaker.use(store, cfg)
    beat = queue.heartbeat(store, cfg, item)
    beat(True)
    if item["kind"] == "sentinel_check":
        return _check(store, cfg, Held(platform, beat), item, beat), None
    intents.replay(store, item["subject"])       # finish what an attempt that was cut short had decided
    mark: dict = {}
    with store.gathering():
        state = advance(store, cfg, Held(platform, beat), item["subject"], beat=beat, mark=mark)
    beat(True)                                   # still ours: what is recorded below is this worker's own work
    return state, mark.get("seen") or ""


def _check(store, cfg, platform, item, beat) -> str:
    """One owed check of a benchmark question. What it raises decides what becomes of it: `Blocked` holds back all of its
    kind, no answer puts it back untouched, and a checker that failed uses an attempt."""
    from agents.sentinel import agent as sentinel
    from core import queue
    with store.gathering(), obs.span(store, "sentinel_check"):
        try:
            result = sentinel.run_check(store, cfg, platform, item)
        except sentinel.Blocked as exc:
            # A case may wait for the checker by name as well, after an outage. That is over when it answers; this is over when it may run.
            raise queue.NotNow(queue.CHECKER if exc.dependency == "verifier" else exc.dependency) from exc
    beat(True)
    return result


def carry_on(store, cfg, platform, case_id: str) -> str:
    """After a person's decision: put the case back in the queue.

    A case is only ever moved by whoever holds its row in the queue. In a workspace that is a worker, under the
    worker's identity, at its next run; the app never does agent work itself. On the simulator the case is
    carried on at once, through the same queue row, so the demo answers immediately."""
    import time

    from core import queue
    case = store.get("cases", case_id)
    queue.enqueue(store, "advance", case_id, case["priority"] or 0)
    if not cfg.sim:
        return case["state"]
    item = queue.claim_one(store, cfg, "inline", queue.work_id("advance", case_id))
    if item is None:
        return case["state"]            # a worker holds it and will see the change
    started, before = time.time(), store.my_statements()
    try:
        with obs.attempt(store, item):
            state, seen = _handle(store, effective(cfg, store), platform, item)
        queue.complete(store, item, state, seen, started, store.my_statements() - before)
        return state
    except LostLease:
        return store.get("cases", case_id)["state"]
    except TRANSIENT as exc:            # the decision is on record; the case waits for what did not answer
        queue.postpone(store, cfg, item, exc, started)
        return store.get("cases", case_id)["state"]
    except Exception as exc:
        queue.fail(store, cfg, item, type(exc).__name__, started, ref=obs.failure(exc))
        raise


def run(store, cfg, platform, limit: int = 200, workers: int | None = None, seconds: float | None = None) -> dict:
    """Work every case that can move, most important first, through the queue (core/queue.py).

    `seconds` is how long this run may go on taking new cases. What comes before the queue is tried and, if it
    fails, reported and left for the next run: a fix that cannot be sent must not keep every case waiting."""
    from core import queue
    cfg = effective(cfg, store)
    breaker.use(store, cfg)
    trouble: dict[str, str] = {}

    def part(name, call, otherwise=0):
        try:
            return call()
        except Exception as exc:
            trouble[name] = obs.failure(exc)
            return otherwise

    part("intents", lambda: intents.replay(store, older_than_minutes=5))
    before = set(trouble)
    part("release", lambda: approvals.release_held(store, cfg, platform))
    if set(trouble) - before:           # one fix stopped the round: give each of the others its own chance
        for fix in part("release_list", lambda: store.select("fixes", {"state": "approved"}, columns=["fix_id"]), []):
            part("release", lambda f=fix: approvals.handoff(store, cfg, platform, f["fix_id"]))
    part("waiting", lambda: queue.release_ready(store, cfg))
    queued = part("fill", lambda: queue.fill(store, STEPS))

    def handle(item):
        return _handle(store, cfg, platform, item)

    out = queue.drain(store, cfg, platform, handle, workers or int(cfg.setting("queue.workers")), limit, seconds)
    part("log", lambda: activity(store, ACTOR, "pipeline.run", "", {**out, "queued": queued, **({"trouble": trouble} if trouble else {})}))
    return {**out, "trouble": len(trouble)} if trouble else out
