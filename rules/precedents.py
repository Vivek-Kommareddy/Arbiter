"""Precedent logic: settled patterns, and the rulings of data governance on one question or on a whole metric.

A precedent is what people settled, so it never outlives the ruling it came from. A case dismissed without action
settles nothing, and a case whose verdict was replaced no longer speaks for the old one.

A ruling is another thing. Governance makes it, an admin approves it, and only they change or end it: no case that closes does.
It says which definition stands, so it settles a dispute about definitions and nothing else."""
from __future__ import annotations

import hashlib

from core import intents, util
from core.log import activity


def for_case(store, case: dict) -> list[dict]:
    """The rulings in force for this case, on its question and on its metric, then earlier settled cases with the same pattern.

    A ruling is returned only when the case's own evidence already amounts to a dispute about definitions: a stale table stays a
    stale table, whether the ruling was made for the metric or for this very question."""
    rows = [p for p in store.select("precedents", {"pattern_key": case["pattern_key"], "state": "active"}) if p["scope"] != "metric" and not p["binding"]] if case.get("pattern_key") else []
    rows.sort(key=lambda p: p["decided_at"] or "")
    general = in_force(store, case.get("metric"), case.get("domain"))
    held = _on_question(store, case.get("pattern_key"), util.iso()) + ([general] if general else [])
    return (held if held and _is_dispute(store, case) else []) + rows


def _now(p: dict, at: str) -> bool:
    return (p["effective_from"] or "") <= at and (not p["expires_at"] or at < p["expires_at"])


def on_question(store, pattern_key: str | None, at: str | None = None) -> dict | None:
    """The ruling on one exact question that applies at a moment: the latest of them."""
    return next(iter(_on_question(store, pattern_key, at or util.iso())), None)


def on_questions(store, keys) -> dict[str, dict]:
    """{question: the ruling on it that applies now}, for many questions at once."""
    rows = store.select("precedents", {"pattern_key": ("in", sorted(keys)), "state": "active", "binding": True}) if keys else []
    return {p["pattern_key"]: p for p in sorted(rows, key=lambda p: p["decided_at"] or "") if p["scope"] != "metric" and _now(p, util.iso())}


def _on_question(store, pattern_key: str | None, at: str) -> list[dict]:
    rows = [p for p in store.select("precedents", {"pattern_key": pattern_key, "state": "active", "binding": True}) if p["scope"] != "metric" and _now(p, at)] if pattern_key else []
    return sorted(rows, key=lambda p: p["decided_at"] or "", reverse=True)


def in_force(store, metric: str | None, domain: str | None, at: str | None = None) -> dict | None:
    """The ruling on a metric that applies at a moment. One made for the case's own subject area goes before a general one, and
    the latest decision before an earlier one: a ruling for a limited time sets the standing one aside only for that time."""
    if not metric:
        return None
    at = at or util.iso()
    rows = [p for p in store.select("precedents", {"scope": "metric", "metric": metric, "state": "active"})
            if p["domain"] in (None, domain) and _now(p, at)]
    return max(rows, key=lambda p: (p["domain"] is not None, p["decided_at"] or "", p["effective_from"] or ""), default=None)


def _is_dispute(store, case: dict) -> bool:
    from rules import engine
    findings = store.select("findings", {"case_id": case["case_id"]}, order="created_at asc")
    return bool(findings) and engine.decide(findings, engine.active_rules(store))["verdict"] == "org_disagrees"


def reached(store, ruling: dict) -> list[str]:
    """The cases a ruling could settle: those about its metric, or those that asked its question."""
    if ruling.get("scope") == "metric" or not ruling.get("pattern_key"):
        return disputes(store, ruling.get("metric"), ruling.get("domain"))
    return [c["case_id"] for c in store.select("cases", {"pattern_key": ruling["pattern_key"], "planted": False}, columns=["case_id"])]


def disputes(store, metric: str | None, domain: str | None = None) -> list[str]:
    """The cases about a metric that a ruling on it could settle."""
    return [c["case_id"] for c in store.select("cases", {"metric": metric}) if domain in (None, c["domain"]) and not c["planted"]] if metric else []


def record(store, case: dict, verdict: dict, decision: str, actor: str = "librarian") -> str | None:
    """A closed case becomes a precedent, or strengthens the one that exists. None when the case settled nothing. A ruling of data
    governance on the same question is left as it is: it neither ends nor changes because a case was closed."""
    from core import approvals, learning
    if learning.ruling(store, store.get("cases", case["case_id"]) or case, approvals.current_verdict(store, case["case_id"]))[0] == "undetermined":
        learning.absorb(store, None, case["case_id"])       # what was learned when the review was signed is taken back
        return None
    existing = [p for p in store.select("precedents", {"pattern_key": case["pattern_key"], "state": "active", "binding": False}) if p["scope"] != "metric"]
    same = next((p for p in existing if p["verdict"] == verdict["verdict"] and (p["sub_cause"] or None) == (verdict.get("sub_cause") or None)), None)
    if same:
        cases = sorted(set((same["cases"] or []) + [case["case_id"]]))
        store.update("precedents", {"precedent_id": same["precedent_id"]}, {
            "cases": cases, "case_count": len(cases), "last_seen": util.iso(),
            "decision": decision or same["decision"]})
        return same["precedent_id"]
    pid = util.new_id("prec")
    supersedes = existing[-1]["precedent_id"] if existing else None       # a different ruling on the same pattern replaces the old one
    intents.run(store, "precedent.record", case["case_id"], None, [
        {"do": "update", "table": "precedents", "where": {"precedent_id": old["precedent_id"]}, "values": {"state": "superseded"}} for old in existing] + [{"do": "insert", "table": "precedents", "row": {
        "precedent_id": pid, "pattern_key": case["pattern_key"], "domain": case.get("domain"), "verdict": verdict["verdict"],
        "sub_cause": verdict.get("sub_cause"), "decision": decision, "binding": False, "cases": [case["case_id"]],
        "case_count": 1, "state": "active", "supersedes": supersedes, "decided_at": util.iso(), "last_seen": util.iso(), "scope": "pattern"}},
        intents.log(actor, "precedent.recorded", pid, {"case_id": case["case_id"], "binding": False})])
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


# ---- rulings of data governance --------------------------------------------------------------------
def about_question(pattern_key: str) -> str:
    """How a proposal names the question it is about: without its words, which belong to the person who asked."""
    return "question " + hashlib.sha256(pattern_key.encode()).hexdigest()[:12]


def starts(effective_from: str | None, expires_at: str | None) -> str:
    """When a ruling begins: now, unless a later day was named. One that is over by then is refused."""
    start = util.iso(effective_from) if effective_from else util.iso()
    if expires_at and util.iso(expires_at) <= start:
        raise ValueError("a ruling must end after it starts")
    return start


def record_ruling(store, metric: str, domain: str | None, decision: str, by: str, reason: str, effective_from: str | None = None, expires_at: str | None = None,
                  question: dict | None = None, seen=None) -> str:
    """A governance lead rules which definition of a metric stands, or which one answers the exact question of the case
    `question`. It waits as a proposal of the kind `metric_ruling` and decides nothing until an admin approves it (core/learning.py).
    `seen`: the store without the cases that not everybody may see. Only those are counted, or the count would tell of the others."""
    from core import learning
    start = starts(effective_from, expires_at)
    target = about_question(question["pattern_key"]) if question else metric + (f" in {domain}" if domain else "")
    if store.select("proposals", {"kind": "metric_ruling", "target": target, "state": "proposed"}, limit=1):
        raise ValueError(f"a ruling on this {'question' if question else 'metric'} is already waiting for an admin")
    pid = util.new_id("prec")
    store.insert("precedents", {"precedent_id": pid, "pattern_key": question and question["pattern_key"], "domain": domain, "verdict": "org_disagrees", "decision": decision, "binding": True, "cases": [question["case_id"]] if question else [],
                                "case_count": int(bool(question)), "state": "proposed", "decided_at": util.iso(), "last_seen": util.iso(), "scope": "pattern" if question else "metric", "metric": metric,
                                "effective_from": start, "expires_at": expires_at})
    activity(store, by, "precedent.ruling", pid, {"metric": metric, "reason": reason, **({"case_id": question["case_id"]} if question else {})})
    learning._propose(store, "metric_ruling", target, {"precedent_id": pid, "case_id": question and question["case_id"], "metric": metric, "domain": domain, "decision": decision, "effective_from": start, "expires_at": expires_at},
                      {"reason": reason}, {"cases": len(reached(seen or store, store.get("precedents", pid)))}, by)
    return pid


def put_in_force(store, precedent_id: str, by: str) -> None:
    """An admin approved the ruling. An older one on the same question, or the same metric and subject area, applies until this one starts, and
    again after it ends. One without an end replaces it."""
    new = store.get("precedents", precedent_id)
    if new["expires_at"] and new["expires_at"] <= util.iso():
        raise ValueError("this ruling has already ended, so approving it would settle nothing: refuse it, and ask for a new one if it is still needed")
    about = {"scope": "metric", "metric": new["metric"]} if new["scope"] == "metric" else {"scope": ("!=", "metric"), "pattern_key": new["pattern_key"]}
    for old in store.select("precedents", {**about, "binding": True, "state": "active"}) if not new["expires_at"] else []:
        if old["domain"] == new["domain"] and old["precedent_id"] != precedent_id:
            later = new["effective_from"] > util.iso()
            until = min(filter(None, (old["expires_at"], new["effective_from"])))
            store.update("precedents", {"precedent_id": old["precedent_id"]}, {"expires_at": until} if later else {"state": "superseded"})
            store.update("precedents", {"precedent_id": precedent_id}, {"supersedes": old["precedent_id"]})
    store.update("precedents", {"precedent_id": precedent_id, "state": "proposed"}, {"state": "active"})
    activity(store, by, "precedent.in_force", precedent_id, {"metric": new["metric"]})


def in_force_or_refuse(store, precedent_id: str) -> None:
    held = store.get("precedents", precedent_id)
    if not held or not held["binding"] or held["state"] != "active":
        raise ValueError("this ruling is not in force")
    if held["expires_at"] and held["expires_at"] <= util.iso():
        raise ValueError("this ruling has already ended")


def end(store, precedent_id: str, by: str, reason: str) -> dict:
    """Take a ruling out of force. From then on the disputes it settled go to a person again, so one admin is enough."""
    in_force_or_refuse(store, precedent_id)
    store.update("precedents", {"precedent_id": precedent_id, "state": "active"}, {"state": "withdrawn", "expires_at": util.iso()})
    activity(store, by, "precedent.ended", precedent_id, {"reason": reason})
    return store.get("precedents", precedent_id)


def refuse(store, precedent_id: str, by: str) -> None:
    store.update("precedents", {"precedent_id": precedent_id, "state": "proposed"}, {"state": "rejected"})
    activity(store, by, "precedent.refused", precedent_id, {})


def retire_stale(store, days: int = 120, actor: str = "librarian") -> int:
    """Patterns that no longer hold are retired, and so are rulings whose end has passed. Binding governance decisions are kept."""
    cutoff, now, n = util.ago(days=days), util.iso(), 0
    for p in store.select("precedents", {"state": "active"}):
        ended = p["expires_at"] and p["expires_at"] <= now
        if ended or (not p["binding"] and (p["last_seen"] or "") < cutoff):
            store.update("precedents", {"precedent_id": p["precedent_id"]}, {"state": "expired" if ended else "retired"})
            activity(store, actor, "precedent.retired", p["precedent_id"], {})
            n += 1
    return n
