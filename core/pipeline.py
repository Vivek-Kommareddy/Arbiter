"""The case lifecycle: nine states, one fixed order.

Agents run as steps in a set order, not as a free conversation. Every step is
logged, repeatable and easy to stop. `advance` moves one case as far as it can
go and returns where it stopped; it stops wherever a person is needed.
"""
from __future__ import annotations

from agents.base import Ctx
from agents.diagnoser.agent import Diagnoser
from agents.hunter.agent import Hunter
from agents.reader.agent import Reader
from agents.steward import agent as steward
from agents.tracer.agent import Tracer
from agents.verifier.agent import Verifier
from board.cases import priority, set_state
from core import approvals, controls, fixes as fixlib, learning, recalls, util
from core.config import effective
from core.log import activity, setting
from rules import engine, precedents

CASE_AGENTS = [Reader(), Verifier(), Diagnoser(), Hunter(), Tracer()]   # the original five; FRIDAY's roster adds Forensic and Analyst
ACTOR = "pipeline"


def advance(store, cfg, platform, case_id: str, max_steps: int = 12) -> str:
    cfg = effective(cfg, store)
    for _ in range(max_steps):
        case = store.get("cases", case_id)
        step = STEPS.get(case["state"])
        if step is None or controls.stopped(store):
            return case["state"]
        if not step(store, cfg, platform, case):
            return store.get("cases", case_id)["state"]
    return store.get("cases", case_id)["state"]


def _open(store, cfg, platform, case) -> bool:
    set_state(store, case["case_id"], "enrich", ACTOR)
    return True


def _enrich(store, cfg, platform, case) -> bool:
    """Attach the earlier similar cases and, where the platform can say, the domain and owner."""
    turn = store.get("turns", case["turn_id"]) or {}
    context = platform.describe(turn.get("question") or "")
    related = [c["case_id"] for c in store.select("cases", {"pattern_key": case["pattern_key"]}) if c["case_id"] != case["case_id"]][:5]
    more = {"related_cases": related}
    if context.domain:
        more["domain"] = context.domain
    if context.owner:
        more["owner"] = context.owner
    set_state(store, case["case_id"], "investigate", ACTOR, **more)
    return True


def covering_case(store, case) -> dict | None:
    """A shipped fix whose failure region already covers this case's question, given before the fix."""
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
        if case["pattern_key"] in keys:
            return other
    return None


def _investigate(store, cfg, platform, case) -> bool:
    """FRIDAY runs the investigation: it plans, dispatches the agents, checks them and keeps the board."""
    from agents.friday import agent as friday
    result = friday.supervise(store, cfg, platform, case)
    known = result["known"]
    more = {"note": f"known pattern: already fixed under {known['case_id']}", "related_cases": [known["case_id"]]} if known else {}
    set_state(store, case["case_id"], "verdict", ACTOR, **more)
    return True


def _verdict(store, cfg, platform, case) -> bool:
    ctx = Ctx(store, cfg, platform, case)
    findings = ctx.findings()
    v = engine.decide(findings, precedents=precedents.for_case(store, case), review_threshold=cfg.threshold("review_confidence", 0.7))
    if (case["note"] or "").startswith("known pattern") and case["related_cases"]:
        # The same failure was already ruled on and fixed. This answer was given before the fix shipped.
        earlier = approvals.current_verdict(store, case["related_cases"][0])
        if earlier:
            v = {"verdict": earlier["verdict"], "sub_cause": earlier["sub_cause"], "confidence": min(earlier["confidence"], 0.9),
                 "rule": "known_pattern", "rules_version": v["rules_version"], "precedents": v["precedents"],
                 "support": {"for": ["shipped_fix"], "against": []}, "needs_review": False}
    from agents.friday import agent as friday
    held = friday.must_review(store, case["case_id"])
    if held and v["rule"] != "known_pattern":
        v = {**v, "needs_review": True, "support": {**(v.get("support") or {}), "held_by": held}}
    extra = [r for r in (setting(store, "rules.always_review", []) or []) if r == v["rule"]]
    if extra:                                    # an approved proposal put this rule under standing review
        v = {**v, "needs_review": True}
    _write_verdict(store, case, v)
    board = {f["claim"]: f["value"] for f in findings}
    region, impact = board.get("failure_region") or {}, board.get("impact") or {}
    reach, tier = int(region.get("failed") or 0), int(impact.get("tier") or 0)
    more = {"cause": v["verdict"], "sub_cause": v["sub_cause"], "confidence": v["confidence"], "reach": reach, "impact": tier,
            "priority": priority(v["verdict"], reach, tier, len(case["turn_ids"] or [])),
            "assets": sorted(set((case["assets"] or []) + (region.get("assets") or [])))}
    if case["planted"]:
        caught = "answer_incorrect" in board or v["verdict"] in ("ai_wrong", "data_wrong")
        set_state(store, case["case_id"], "close", ACTOR, note="planted test: " + ("caught" if caught else "MISSED"), **more)
        activity(store, "auditor", "planted.caught" if caught else "planted.missed", case["case_id"], {"verdict": v["verdict"]})
        if not caught:
            approvals.alert(store, "planted_missed", "A planted bad case was not caught. Check the rules and the Verifier.", case["case_id"])
        return False
    if v["needs_review"]:
        if v["verdict"] == "unresolved" and engine.follow_up_would_decide(findings):
            fu = steward.draft_follow_up(ctx)
            approvals.submit(store, cfg, platform, fu["fix_id"])
        set_state(store, case["case_id"], "review", ACTOR, **more)
        return False
    set_state(store, case["case_id"], "act", ACTOR, **more)
    return True


def _write_verdict(store, case, v, reviewer=None, outcome=None, reason=None) -> str:
    for old in store.select("verdicts", {"case_id": case["case_id"]}):
        if not old["superseded"]:
            store.update("verdicts", {"verdict_id": old["verdict_id"]}, {"superseded": True})
    vid = util.new_id("vdt")
    store.insert("verdicts", {"verdict_id": vid, "case_id": case["case_id"], "verdict": v["verdict"], "sub_cause": v.get("sub_cause"),
                              "confidence": v["confidence"], "rule": v["rule"], "rules_version": v.get("rules_version"),
                              "precedents": v.get("precedents") or [], "support": v.get("support") or {}, "reviewer": reviewer,
                              "review_outcome": outcome, "review_reason": reason, "superseded": False, "created_at": util.iso(),
                              "reviewed_at": util.iso() if reviewer else None})
    activity(store, reviewer or "rules", "verdict.issued", case["case_id"], {"verdict": v["verdict"], "sub_cause": v.get("sub_cause"), "confidence": v["confidence"], "rule": v["rule"]})
    return vid


def review(store, cfg, platform, case_id: str, reviewer: str, outcome: str, reason: str,
           verdict: str | None = None, sub_cause: str | None = None) -> str:
    """A person confirms or overturns a verdict, with a reason."""
    cfg = effective(cfg, store)
    case = store.get("cases", case_id)
    if case is None or case["state"] != "review":
        raise ValueError("this case is not waiting for review")
    if outcome not in ("confirmed", "overturned", "closed_no_action"):
        raise ValueError("outcome must be confirmed, overturned or closed_no_action")
    if len((reason or "").strip()) < 10:
        raise ValueError("a written reason of at least 10 characters is required")
    current = approvals.current_verdict(store, case_id)
    if outcome == "overturned":
        from board.schema import SUB_CAUSES, VERDICTS
        if verdict not in VERDICTS or (verdict == "ai_wrong" and sub_cause not in SUB_CAUSES):
            raise ValueError("an overturned verdict needs the reviewer's verdict (and a sub-cause when the AI is wrong)")
        store.update("verdicts", {"verdict_id": current["verdict_id"]}, {"reviewer": reviewer, "review_outcome": "overturned", "review_reason": reason, "reviewed_at": util.iso()})
        _write_verdict(store, case, {"verdict": verdict, "sub_cause": sub_cause if verdict == "ai_wrong" else None, "confidence": 0.99,
                                     "rule": "human_review", "rules_version": current.get("rules_version"), "precedents": current.get("precedents")},
                       reviewer, "confirmed", reason)
        store.update("cases", {"case_id": case_id}, {"cause": verdict, "sub_cause": sub_cause if verdict == "ai_wrong" else None, "confidence": 0.99})
        hit = approvals.suspend_for_case(store, cfg, case_id, "a verdict was overturned by a reviewer")
        activity(store, reviewer, "verdict.overturned", case_id, {"from": current["verdict"], "to": verdict, "reason": reason, "auto_suspended": hit})
    else:
        store.update("verdicts", {"verdict_id": current["verdict_id"]}, {"reviewer": reviewer, "review_outcome": "confirmed", "review_reason": reason, "reviewed_at": util.iso()})
        activity(store, reviewer, "verdict.confirmed", case_id, {"verdict": current["verdict"], "reason": reason})
    learning.absorb(store, cfg, case_id)         # a person's ruling is what the system learns from
    for fix in store.select("fixes", {"case_id": case_id}):     # an unanswered follow-up question is withdrawn
        if fix["type"] == "follow_up" and fix["state"] in ("drafted", "awaiting_approval"):
            store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "rejected", "reason": "withdrawn: the case was reviewed"})
    if outcome == "closed_no_action" or any(f["state"] == "rejected" and f["type"] not in ("follow_up",) for f in store.select("fixes", {"case_id": case_id})):
        set_state(store, case_id, "close", reviewer, note="closed by a reviewer without further action")
    else:
        set_state(store, case_id, "act", reviewer)
    return advance(store, cfg, platform, case_id)


def second_look(store, cfg, case_id: str, reviewer: str, agrees: bool, reason: str) -> None:
    """The Auditor's sampled second human look at a closed case."""
    cfg = effective(cfg, store)
    current = approvals.current_verdict(store, case_id)
    if not current:
        raise ValueError("no verdict to review")
    if len((reason or "").strip()) < 10:
        raise ValueError("a written reason of at least 10 characters is required")
    store.update("verdicts", {"verdict_id": current["verdict_id"]}, {"reviewer": reviewer, "review_outcome": "confirmed" if agrees else "overturned",
                                                                    "review_reason": reason, "reviewed_at": util.iso()})
    activity(store, reviewer, "verdict.second_look", case_id, {"agrees": agrees, "reason": reason})
    if not agrees:
        approvals.suspend_for_case(store, cfg, case_id, "a verdict was overturned on a second look")
    else:
        learning.absorb(store, cfg, case_id)
    learning.propose(store, cfg)


def _act(store, cfg, platform, case) -> bool:
    ctx = Ctx(store, cfg, platform, case)
    if not [f for f in store.select("fixes", {"case_id": case["case_id"]}) if f["type"] != "follow_up" and f["state"] != "rejected"]:
        steward.draft(ctx, approvals.current_verdict(store, case["case_id"]), reply_only=(case["note"] or "").startswith("known pattern"))
    set_state(store, case["case_id"], "prove", ACTOR)
    return True


def _prove(store, cfg, platform, case) -> bool:
    """Prove each behaviour-changing fix, then let the drafts wait at the approval desk."""
    ctx = Ctx(store, cfg, platform, case)
    verdict = approvals.current_verdict(store, case["case_id"])
    all_fixes = [f for f in store.select("fixes", {"case_id": case["case_id"]}, order="created_at asc") if f["type"] not in ("follow_up", "recall_notice")]
    primaries = [f for f in all_fixes if f["type"] not in steward.REPLY_TYPES or f["type"] == "explanation"]
    replies = [f for f in all_fixes if f["type"] == "reply"]
    for fix in primaries:
        if fix["state"] == "drafted":
            if approvals.type_policy(cfg, fix["type"]).get("needs_proof") and not fix.get("proof"):
                fixlib.prove(ctx, fix, verdict)
            approvals.submit(store, cfg, platform, fix["fix_id"])
    primaries = [store.get("fixes", f["fix_id"]) for f in primaries]
    if any(f["state"] == "rejected" for f in primaries):
        set_state(store, case["case_id"], "review", ACTOR, note="a drafted fix was rejected at the approval desk")
        return False
    if all(f["state"] in approvals.DONE for f in primaries):
        for r in replies:
            if r["state"] == "drafted":
                approvals.submit(store, cfg, platform, r["fix_id"])   # the reply waits until the fix has shipped
        replies = [store.get("fixes", r["fix_id"]) for r in replies]
        if all(r["state"] in approvals.TERMINAL for r in replies):
            set_state(store, case["case_id"], "close", ACTOR)
            return True
    return False   # waiting at the approval desk, or for outbound to be switched on


def _close(store, cfg, platform, case) -> bool:
    if case["planted"]:
        return False
    if case["cause"] in ("ai_wrong", "data_wrong"):
        recalls.sweep(store, cfg, platform, case)
    set_state(store, case["case_id"], "learn", ACTOR, closed_at=case["closed_at"] or util.iso())
    _learn(store, cfg, platform, store.get("cases", case["case_id"]))
    return False


def _learn(store, cfg, platform, case) -> None:
    """The case becomes a precedent, a benchmark item, a memory pattern and a ledger entry."""
    verdict = approvals.current_verdict(store, case["case_id"])
    if not verdict:
        return
    shipped = [f for f in store.select("fixes", {"case_id": case["case_id"]}) if f["state"] in approvals.DONE and f["type"] not in ("reply", "follow_up")]
    decision = "; ".join(f"{f['type'].replace('_', ' ')} → {f['target']}" for f in shipped) or "no fix shipped"
    precedents.record(store, case, verdict, decision)
    if verdict["verdict"] == "ai_wrong":
        for f in store.select("findings", {"case_id": case["case_id"], "claim": "answer_incorrect"}):
            from core import benchmark
            turn = store.get("turns", case["turn_id"])
            if turn:
                benchmark.add(store, turn["question"], f["value"]["verified_value"], "correction", case["assets"])
    activity(store, "librarian", "case.learned", case["case_id"], {"verdict": verdict["verdict"], "decision": decision})


STEPS = {"open": _open, "enrich": _enrich, "investigate": _investigate, "verdict": _verdict, "act": _act, "prove": _prove, "close": _close}


def run(store, cfg, platform, limit: int = 200, workers: int | None = None) -> dict:
    """Work every case that can move, most important first, through the queue (core/queue.py)."""
    from core import queue
    cfg = effective(cfg, store)
    approvals.release_held(store, cfg, platform)
    queued = queue.fill(store, STEPS)

    def handle(item):
        # Two jobs filling the queue at the same moment can queue one case twice. Only one item works it.
        others = store.select("work", {"kind": "advance", "subject": item["subject"], "state": "leased"}, columns=["work_id"])
        if any(o["work_id"] < item["work_id"] for o in others):
            return "duplicate", None
        state = advance(store, cfg, platform, item["subject"])
        case = store.get("cases", item["subject"])
        return state, f"{case['state']}@{case['updated_at']}"

    out = queue.drain(store, cfg, platform, handle, workers or int(cfg.get("queue.workers", 1)), limit)
    activity(store, ACTOR, "pipeline.run", "", {**out, "queued": queued})
    return out
