"""Precedent logic: settled patterns, binding decisions, rulings on a whole metric, immune memory.

A precedent is what people settled, so it never outlives the ruling it came from. A case dismissed without action
settles nothing, and a case whose verdict was replaced no longer speaks for the old one."""
from __future__ import annotations

from core import intents, util
from core.log import activity


def for_case(store, case: dict) -> list[dict]:
    """Earlier settled cases with the same pattern, binding ones first, then the ruling on the case's metric that is in force.

    A ruling on a metric says which definition stands. It answers a dispute about definitions and nothing else, so it is
    returned only when the case's own evidence already amounts to one: a stale table under the same metric stays a stale table."""
    rows = [p for p in store.select("precedents", {"pattern_key": case["pattern_key"], "state": "active"}) if p["scope"] != "metric"] if case.get("pattern_key") else []
    rows.sort(key=lambda p: (not p["binding"], p["decided_at"] or ""))
    held = in_force(store, case.get("metric"), case.get("domain"))
    return rows + ([held] if held and _is_dispute(store, case) else [])


def in_force(store, metric: str | None, domain: str | None, at: str | None = None) -> dict | None:
    """The ruling on a metric that applies at a moment. One made for the case's own subject area goes before a general one, and
    the latest decision before an earlier one: a ruling for a limited time sets the standing one aside only for that time."""
    if not metric:
        return None
    at = at or util.iso()
    rows = [p for p in store.select("precedents", {"scope": "metric", "metric": metric, "state": "active"})
            if p["domain"] in (None, domain) and (p["effective_from"] or "") <= at and (not p["expires_at"] or at < p["expires_at"])]
    return max(rows, key=lambda p: (p["domain"] is not None, p["decided_at"] or "", p["effective_from"] or ""), default=None)


def _is_dispute(store, case: dict) -> bool:
    from rules import engine
    findings = store.select("findings", {"case_id": case["case_id"]}, order="created_at asc")
    return bool(findings) and engine.decide(findings, engine.active_rules(store))["verdict"] == "org_disagrees"


def disputes(store, metric: str | None, domain: str | None = None) -> list[str]:
    """The cases about a metric that a ruling on it could settle."""
    return [c["case_id"] for c in store.select("cases", {"metric": metric}) if domain in (None, c["domain"]) and not c["planted"]] if metric else []


def record(store, case: dict, verdict: dict, decision: str, binding: bool = False, actor: str = "librarian") -> str | None:
    """A closed case becomes a precedent, or strengthens the one that exists. None when the case settled nothing."""
    if not binding:
        from core import approvals, learning
        if learning.ruling(store, store.get("cases", case["case_id"]) or case, approvals.current_verdict(store, case["case_id"]))[0] == "undetermined":
            learning.absorb(store, None, case["case_id"])       # what was learned when the review was signed is taken back
            return None
    existing = [p for p in store.select("precedents", {"pattern_key": case["pattern_key"], "state": "active"}) if p["scope"] != "metric"]
    same = next((p for p in existing if p["verdict"] == verdict["verdict"] and (p["sub_cause"] or None) == (verdict.get("sub_cause") or None)), None)
    if same:
        cases = sorted(set((same["cases"] or []) + [case["case_id"]]))
        store.update("precedents", {"precedent_id": same["precedent_id"]}, {
            "cases": cases, "case_count": len(cases), "last_seen": util.iso(), "binding": bool(same["binding"] or binding),
            "decision": decision or same["decision"]})
        return same["precedent_id"]
    pid = util.new_id("prec")
    supersedes = existing[-1]["precedent_id"] if existing else None       # a different ruling on the same pattern replaces the old one
    intents.run(store, "precedent.record", case["case_id"], None, [
        {"do": "update", "table": "precedents", "where": {"precedent_id": old["precedent_id"]}, "values": {"state": "superseded"}} for old in existing] + [{"do": "insert", "table": "precedents", "row": {
        "precedent_id": pid, "pattern_key": case["pattern_key"], "domain": case.get("domain"), "verdict": verdict["verdict"],
        "sub_cause": verdict.get("sub_cause"), "decision": decision, "binding": binding, "cases": [case["case_id"]],
        "case_count": 1, "state": "active", "supersedes": supersedes, "decided_at": util.iso(), "last_seen": util.iso(), "scope": "pattern"}},
        intents.log(actor, "precedent.recorded", pid, {"case_id": case["case_id"], "binding": binding})])
    return pid


def withdraw(store, case_id: str, verdict: str | None, sub_cause: str | None, actor: str = "librarian") -> int:
    """A person ruled on a case: precedents that rest on it and say something else lose it, and one that rests on nothing
    else is withdrawn. Decisions a governance lead made stand until governance changes them."""
    n = 0
    for p in store.select("precedents", {"state": "active", "binding": False}):
        if case_id not in (p["cases"] or []) or (verdict and (p["verdict"], p["sub_cause"] or None) == (verdict, sub_cause)):
            continue
        cases = [c for c in p["cases"] if c != case_id]
        store.update("precedents", {"precedent_id": p["precedent_id"]}, {"cases": cases, "case_count": len(cases), **({} if cases else {"state": "withdrawn"})})
        if not cases:
            activity(store, actor, "precedent.withdrawn", p["precedent_id"], {"case_id": case_id})
        n += 1
    return n


# ---- rulings on a whole metric ---------------------------------------------------------------------
def record_ruling(store, metric: str, domain: str | None, decision: str, by: str, reason: str, effective_from: str | None = None, expires_at: str | None = None, seen=None) -> str:
    """A governance lead rules which definition of a metric stands. It waits as a proposal of the kind `metric_ruling` and
    decides nothing until an admin approves it (core/learning.py). `seen`: the store without the cases that not everybody may
    see. Only those are counted, or the count would say how many of the others are such a dispute."""
    from core import learning
    start = util.iso(effective_from) if effective_from else util.iso()
    if expires_at and util.iso(expires_at) <= start:
        raise ValueError("a ruling must end after it starts")
    target = metric + (f" in {domain}" if domain else "")
    if store.select("proposals", {"kind": "metric_ruling", "target": target, "state": "proposed"}, limit=1):
        raise ValueError("a ruling on this metric is already waiting for an admin")
    pid = util.new_id("prec")
    store.insert("precedents", {"precedent_id": pid, "pattern_key": None, "domain": domain, "verdict": "org_disagrees", "decision": decision, "binding": True, "cases": [],
                                "case_count": 0, "state": "proposed", "decided_at": util.iso(), "last_seen": util.iso(), "scope": "metric", "metric": metric,
                                "effective_from": start, "expires_at": expires_at})
    activity(store, by, "precedent.ruling", pid, {"metric": metric, "reason": reason})
    learning._propose(store, "metric_ruling", target, {"precedent_id": pid, "metric": metric, "domain": domain, "decision": decision, "effective_from": start, "expires_at": expires_at},
                      {"reason": reason}, {"cases": len(disputes(seen or store, metric, domain))}, by)
    return pid


def put_in_force(store, precedent_id: str, by: str) -> None:
    """An admin approved the ruling. An older one on the same metric and subject area applies until this one starts, and
    again after it ends. One without an end replaces it."""
    new = store.get("precedents", precedent_id)
    if new["expires_at"] and new["expires_at"] <= util.iso():
        raise ValueError("this ruling has already ended, so approving it would settle nothing: refuse it, and ask for a new one if it is still needed")
    for old in store.select("precedents", {"scope": "metric", "metric": new["metric"], "state": "active"}) if not new["expires_at"] else []:
        if old["domain"] == new["domain"] and old["precedent_id"] != precedent_id:
            later = new["effective_from"] > util.iso()
            until = min(filter(None, (old["expires_at"], new["effective_from"])))
            store.update("precedents", {"precedent_id": old["precedent_id"]}, {"expires_at": until} if later else {"state": "superseded"})
            store.update("precedents", {"precedent_id": precedent_id}, {"supersedes": old["precedent_id"]})
    store.update("precedents", {"precedent_id": precedent_id, "state": "proposed"}, {"state": "active"})
    activity(store, by, "precedent.in_force", precedent_id, {"metric": new["metric"]})


def refuse(store, precedent_id: str, by: str) -> None:
    store.update("precedents", {"precedent_id": precedent_id, "state": "proposed"}, {"state": "rejected"})
    activity(store, by, "precedent.refused", precedent_id, {})


def retire_stale(store, days: int = 120, actor: str = "librarian") -> int:
    """Patterns that no longer hold are retired, and so are rulings whose end has passed. Binding governance decisions are kept."""
    cutoff, now, n = util.ago(days=days), util.iso(), 0
    for p in store.select("precedents", {"state": "active"}):
        ended = p["scope"] == "metric" and p["expires_at"] and p["expires_at"] <= now
        if ended or (not p["binding"] and (p["last_seen"] or "") < cutoff):
            store.update("precedents", {"precedent_id": p["precedent_id"]}, {"state": "expired" if ended else "retired"})
            activity(store, actor, "precedent.retired", p["precedent_id"], {})
            n += 1
    return n
