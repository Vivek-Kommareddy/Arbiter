"""Precedent logic: settled patterns, binding decisions, immune memory."""
from __future__ import annotations

from core import util
from core.log import activity


def for_case(store, case: dict) -> list[dict]:
    """Earlier settled cases with the same pattern. Binding ones come first."""
    if not case.get("pattern_key"):
        return []
    rows = [p for p in store.select("precedents", {"pattern_key": case["pattern_key"]}) if p["state"] == "active"]
    return sorted(rows, key=lambda p: (not p["binding"], p["decided_at"] or ""), reverse=False)


def record(store, case: dict, verdict: dict, decision: str, binding: bool = False, actor: str = "librarian") -> str:
    """A closed case becomes a precedent, or strengthens the one that exists."""
    existing = [p for p in store.select("precedents", {"pattern_key": case["pattern_key"]}) if p["state"] == "active"]
    same = next((p for p in existing if p["verdict"] == verdict["verdict"] and (p["sub_cause"] or None) == (verdict.get("sub_cause") or None)), None)
    if same:
        cases = sorted(set((same["cases"] or []) + [case["case_id"]]))
        store.update("precedents", {"precedent_id": same["precedent_id"]}, {
            "cases": cases, "case_count": len(cases), "last_seen": util.iso(), "binding": bool(same["binding"] or binding),
            "decision": decision or same["decision"]})
        return same["precedent_id"]
    pid = util.new_id("prec")
    supersedes = None
    for old in existing:   # a different ruling on the same pattern replaces the old one
        store.update("precedents", {"precedent_id": old["precedent_id"]}, {"state": "superseded"})
        supersedes = old["precedent_id"]
    store.insert("precedents", {
        "precedent_id": pid, "pattern_key": case["pattern_key"], "domain": case.get("domain"), "verdict": verdict["verdict"],
        "sub_cause": verdict.get("sub_cause"), "decision": decision, "binding": binding, "cases": [case["case_id"]],
        "case_count": 1, "state": "active", "supersedes": supersedes, "decided_at": util.iso(), "last_seen": util.iso(), "scope": "pattern"})
    activity(store, actor, "precedent.recorded", pid, {"case_id": case["case_id"], "binding": binding})
    return pid


def record_ruling(store, metric: str, domain: str | None, decision: str, by: str, reason: str, effective_from: str | None = None, expires_at: str | None = None) -> str:
    """Keep a governance ruling on a whole metric, with who made it and when it applies.

    It is on record and decides nothing yet: verdicts still follow rulings on one question pattern (`for_case`)."""
    pid = util.new_id("prec")
    store.insert("precedents", {"precedent_id": pid, "pattern_key": None, "domain": domain, "verdict": "org_disagrees", "decision": decision, "binding": True, "cases": [],
                                "case_count": 0, "state": "active", "decided_at": util.iso(), "last_seen": util.iso(), "scope": "metric", "metric": metric,
                                "effective_from": effective_from or util.iso(), "expires_at": expires_at})
    activity(store, by, "precedent.ruling", pid, {"metric": metric, "reason": reason})
    return pid


def retire_stale(store, days: int = 120, actor: str = "librarian") -> int:
    """Patterns that no longer hold are retired. Binding governance decisions are kept."""
    cutoff, n = util.ago(days=days), 0
    for p in store.select("precedents", {"state": "active"}):
        if not p["binding"] and (p["last_seen"] or "") < cutoff:
            store.update("precedents", {"precedent_id": p["precedent_id"]}, {"state": "retired"})
            activity(store, actor, "precedent.retired", p["precedent_id"], {})
            n += 1
    return n
