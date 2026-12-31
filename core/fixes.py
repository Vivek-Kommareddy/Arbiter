"""The fix pipeline: prove by rerun before and after, then watch.

No fix ships without a measured before and after.
"""
from __future__ import annotations

from agents.base import Ctx, rerun
from core.platform import LostLease
from core import privacy, approvals, controls, util
from core.log import activity


def prove(ctx: Ctx, fix: dict, verdict: dict) -> dict:
    """Rerun the failing questions and the living benchmark without and with the fix."""
    store, cfg = ctx.store, ctx.cfg
    blocked = controls.reruns_allowed(store, cfg)
    if blocked:
        proof = {"status": "skipped", "reason": blocked}
        store.update("fixes", {"fix_id": fix["fix_id"]}, {"proof": proof})
        return proof
    store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "proving"})
    try:
        return _prove(ctx, fix, verdict)
    except LostLease:
        raise           # the case is another worker's now, and so is this fix: touch nothing
    except BaseException:
        # A proof that could not finish leaves the fix as it was, so the retry proves it again.
        store.update("fixes", {"fix_id": fix["fix_id"], "state": "proving"}, {"state": "drafted"})
        raise


def _prove(ctx: Ctx, fix: dict, verdict: dict) -> dict:
    store, cfg = ctx.store, ctx.cfg
    candidate = {"type": fix["type"], "sub_cause": verdict.get("sub_cause"), "question": ctx.asked().question, "draft": fix["draft"]}
    asks = verdict.get("sub_cause") == "should_have_asked"

    hunted = {}
    for r in store.select("reruns", {"case_id": ctx.case["case_id"], "purpose": "hunt", "judge": "fail"}):
        hunted.setdefault(r["pattern_key"], r["question"])
    own = ctx.asked().question
    questions = [own] + [q for k, q in hunted.items() if k != ctx.case["pattern_key"]][:7]

    cost, rows = 0.0, []
    def both(question, purpose):
        nonlocal cost
        expected = None
        if not ctx.failed_turn():
            v = ctx.platform.verify(question, None, ctx.asked() if question == own else None)
            expected, cost = v.value, cost + v.cost
        before = rerun(ctx, question, expected, purpose, phase="before", fix_id=fix["fix_id"], accept_clarification=asks)
        after = rerun(ctx, question, expected, purpose, candidate_fix=candidate, phase="after", fix_id=fix["fix_id"], accept_clarification=asks)
        cost += before["cost"] + after["cost"]
        return before["judge"], after["judge"]

    failing = {"total": len(questions), "before_pass": 0, "after_pass": 0}
    for q in questions:
        b, a = both(q, "prove")
        failing["before_pass"] += b == "pass"
        failing["after_pass"] += a == "pass"
        rows.append({"key": ctx.case["pattern_key"] if q == own else ("zq" + privacy._tag(q, "REMOVED")) if cfg.flag("redaction_model") else privacy.key(q),
                     "set": "failing", "before": b, "after": a})

    bench = {"total": 0, "before_pass": 0, "after_pass": 0, "regressions": 0}
    items = store.select("benchmark", {"state": "active"})
    items.sort(key=lambda i: (not (set(i["assets"] or []) & set(ctx.case["assets"] or [])), i["benchmark_id"]))
    for item in items[:12]:
        if controls.reruns_allowed(store, cfg):
            break
        before = rerun(ctx, item["question"], item["verified_value"], "benchmark", phase="before", fix_id=fix["fix_id"])
        after = rerun(ctx, item["question"], item["verified_value"], "benchmark", candidate_fix=candidate, phase="after", fix_id=fix["fix_id"])
        cost += before["cost"] + after["cost"]
        bench["total"] += 1
        bench["before_pass"] += before["judge"] == "pass"
        bench["after_pass"] += after["judge"] == "pass"
        bench["regressions"] += before["judge"] == "pass" and after["judge"] == "fail"
        rows.append({"key": item["pattern_key"], "set": "benchmark", "before": before["judge"], "after": after["judge"]})

    improved = failing["after_pass"] > failing["before_pass"]
    proof = {"status": "passed" if improved and bench["regressions"] == 0 else "failed", "failing": failing, "benchmark": bench,
             "improved": improved, "cost": round(cost, 3), "questions": rows, "identity": cfg.get("identities.hunter"),
             "caution": "Reruns use a service identity, so answers can differ from the original person's."}
    store.update("fixes", {"fix_id": fix["fix_id"], "state": "proving"}, {"proof": proof, "state": "drafted"})   # never over a fix that moved on
    activity(store, "prover", "fix.proved", fix["fix_id"], {"status": proof["status"], "failing": failing, "benchmark": bench}, cost)
    return proof


def watch(store, cfg, platform) -> list[dict]:
    """After the watch period, compare satisfaction in the region with before. A fix that did not help reopens the case."""
    out = []
    for fix in store.select("fixes", {"state": "watching"}):
        if (fix["watch_until"] or "") > util.iso():
            continue
        case = store.get("cases", fix["case_id"])
        keys = {case["pattern_key"]}
        for f in store.select("findings", {"case_id": case["case_id"], "claim": "failure_region"}):
            keys.update(f["value"].get("failing_keys") or [])
        turns = [t for k in keys for t in store.select("turns_redacted", {"pattern_key": k}, columns=["turn_id", "time"])]
        scores = {s["turn_id"]: s["satisfaction"] for s in store.select("scores", {"turn_id": ("in", [t["turn_id"] for t in turns])})}
        before = [scores[t["turn_id"]] for t in turns if t["time"] < fix["handed_off_at"] and t["turn_id"] in scores]
        after = [scores[t["turn_id"]] for t in turns if t["time"] >= fix["handed_off_at"] and t["turn_id"] in scores]
        mean = lambda xs: round(sum(xs) / len(xs), 3) if xs else None  # noqa: E731
        result = {"before": mean(before), "after": mean(after), "turns_before": len(before), "turns_after": len(after)}
        if len(after) < 3:
            result["helped"] = None
            result["note"] = "too few turns after the fix to judge"
            store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "confirmed", "watch_result": result})
        elif result["after"] > (result["before"] or 0):
            result["helped"] = True
            store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "confirmed", "watch_result": result})
        else:
            result["helped"] = False
            store.update("fixes", {"fix_id": fix["fix_id"]}, {"watch_result": result, "state": "confirmed"})
            store.update("cases", {"case_id": case["case_id"]}, {"state": "investigate", "reopened": (case["reopened"] or 0) + 1, "closed_at": None,
                                                                 "note": "reopened: the fix did not raise satisfaction", "updated_at": util.iso()})
            if fix["mode"] == "auto":
                approvals.suspend(store, cfg, fix["type"], "a shipped fix did not help", fix["fix_id"])
            activity(store, "watcher", "case.reopened", case["case_id"], result)
        activity(store, "watcher", "fix.watched", fix["fix_id"], result)
        out.append({"fix_id": fix["fix_id"], **result})
    return out
