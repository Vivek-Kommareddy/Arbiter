"""Stores filled at random, for screens that must be right and fast at any size. Nothing here is a real person, table or figure."""
from __future__ import annotations

import random
from datetime import timedelta

from board.schema import CASE_STATES, FIX_STATES, SUB_CAUSES, VERDICTS
from core import approvals, util
from core.store import SqliteStore

METRICS = ["net_revenue", "claims_paid", "active_members", "readmission_rate", None]
DOMAINS = ["finance", "claims", "clinical", "members"]
TYPES = ["ontology_page", "agent_instruction", "clarification_rule", "access_request", "data_incident", "reply", "decision_brief", "follow_up", "explanation", "recall_notice"]
PROOFS = [None, None, "passed", "failed", "inconclusive", "skipped"]


def empty() -> SqliteStore:
    s = SqliteStore(":memory:")
    s.ensure_schema()
    return s


def fill(s, cases: int, rng: random.Random, turns_per_case: int = 2, days: int = 60, people: int = 40, fixes_per_case: float = 1.5) -> dict:
    """`cases` cases with what hangs on them. Returns the rows that were written, by table: what a test counts from."""
    now = util.now()
    at = lambda most, least=0.0: util.iso(now - timedelta(days=rng.uniform(least, most)))      # noqa: E731
    out: dict[str, list] = {t: [] for t in ("cases", "verdicts", "fixes", "turns_redacted", "signals", "scores", "approvals", "recalls", "activity_log", "findings")}
    for i in range(cases):
        cid, domain, opened = f"case_{i:06d}", rng.choice(DOMAINS), at(days)
        tids = [f"t{i:06d}_{k}" for k in range(rng.randint(1, max(1, 2 * turns_per_case - 1)))]
        for t in tids:
            out["turns_redacted"].append({"turn_id": t, "time": at(days), "conversation_id": t, "channel": "web", "person_hash": f"p_{rng.randrange(people):016x}", "team": rng.choice(["a", "b", "c"]),
                                          "question": f"What was figure {i} last month?", "answer": f"It was {i}.", "cited_assets": [f"main.{domain}.t{i % 7}"], "agent": "agent:x", "status": "ok",
                                          "duration_ms": 5, "pattern_key": f"figure key {i}", "domain": domain})
            out["signals"].append({"turn_id": t, "thumb": rng.choice(["up", "down", "down", None]), "thumb_time": None, "impact_tier": rng.randrange(4), "follow_ups": 0})
            if rng.random() < 0.8:
                out["scores"].append({"turn_id": t, "satisfaction": round(rng.random(), 3)})
        state = rng.choice(CASE_STATES)
        said = state not in ("open", "enrich", "investigate")
        verdict = rng.choice(VERDICTS) if said else None
        sub = rng.choice(SUB_CAUSES) if verdict == "ai_wrong" else None
        out["cases"].append({"case_id": cid, "trigger": rng.choice(["thumbs_down", "silent_failure", "sentinel"]), "state": state, "turn_id": tids[-1], "turn_ids": tids, "pattern_key": f"figure key {i}",
                             "domain": domain, "assets": [f"main.{domain}.t{i % 7}"], "cause": verdict, "sub_cause": sub, "reach": 0, "impact": rng.randrange(4), "priority": round(rng.choice([1.0, 2.0, rng.uniform(1, 9)]), 2),
                             "owner": rng.choice(["one", "two"]), "confidence": 0.9 if said else None, "related_cases": [], "planted": rng.random() < 0.05, "expected_verdict": None, "reopened": 0, "note": None,
                             "opened_at": opened, "updated_at": max(opened, at(days)), "closed_at": max(opened, at(days)) if state in ("close", "learn") else None, "search": f"figure {i}", "reopened_at": None,
                             "reopened_by_fix": None, "metric": rng.choice(METRICS)})
        if said:
            out["verdicts"].append({"verdict_id": f"vrd_{i:06d}", "case_id": cid, "verdict": verdict, "sub_cause": sub, "confidence": round(rng.uniform(0.3, 0.99), 2), "rule": "r", "rules_version": "1", "precedents": [],
                                    "support": {}, "reviewer": rng.choice([None, None, "a@example.com"]), "review_outcome": None, "superseded": False, "created_at": max(opened, at(days)), "contributing": []})
        for k in range(rng.randrange(int(2 * fixes_per_case) + 1) if said else 0):
            fstate, proof, made = rng.choice(FIX_STATES + ["awaiting_approval"] * 6), rng.choice(PROOFS), max(opened, at(days))
            fid, auto = f"fix_{i:06d}_{k}", rng.random() < 0.2
            ftype = rng.choice(TYPES)
            decided = made if fstate in ("approved", "rejected", "handed_off", "watching", "confirmed", "reverted", "failed", "check_at_target", "sending") else None
            sent = made if fstate in ("handed_off", "watching", "confirmed", "reverted") else None
            row = {"fix_id": fid, "case_id": cid, "type": ftype, "target": rng.choice(["x", "y"]), "title": f"{ftype} {i % 5}", "draft": f"Draft {i} {k}. " + "word " * 40, "proof": proof and {"status": proof}, "state": fstate,
                   "mode": "auto" if auto else "manual", "approver": decided and "a@example.com", "reason": None, "auto_checks": [], "handoff_ref": None, "undo": None, "watch_until": None, "watch_result": None,
                   "created_at": made, "decided_at": decided, "handed_off_at": sent, "patch": None, "cause": sub or verdict}
            row["digest"] = approvals.digest(row)
            out["fixes"].append(row)
            if decided:
                sent_back = fstate == "rejected" and rng.random() < 0.3
                out["approvals"].append({"approval_id": "apr_" + fid, "fix_id": fid, "case_id": cid, "decision": "sent_back" if sent_back else "rejected" if fstate == "rejected" else "approved", "mode": "auto" if auto else "manual",
                                         "approver": "policy" if auto else "a@example.com", "reason": "because it is so", "policy": None, "shown": {}, "time": made, "digest": row["digest"], "opened": None})
        if verdict in ("ai_wrong", "data_wrong") and rng.random() < 0.3:
            rstate = rng.choice(["awaiting_signoff", "notified", "acknowledged", "corrected", "withdrawn"])
            out["recalls"].append({"recall_id": f"rcl_{i:06d}", "case_id": cid, "turn_id": tids[0], "person_hash": "p_1", "impact_tier": 2, "state": rstate, "wrong_value": 1.0, "corrected_value": rng.choice([None, 2.0]),
                                   "signed_off_by": None, "notified_at": at(days) if rstate in ("notified", "acknowledged", "withdrawn") else None, "acknowledged_at": None, "created_at": opened, "reason": rng.choice(["corrected", "source_was_stale", "unknown"])})
        if rng.random() < 0.5:
            out["activity_log"].append({"activity_id": f"act_{i:06d}", "time": at(days), "actor": "verifier", "action": "agent.run", "subject": cid, "detail": {}, "cost": round(rng.random(), 3)})
        if verdict == "org_disagrees":
            out["findings"].append({"finding_id": f"fnd_{i:06d}", "case_id": cid, "agent": "reconciler", "claim": "dual_definition", "value": {"metric": out["cases"][-1]["metric"] or "x", "definitions": 2}, "evidence": [], "confidence": 0.9,
                                    "cost": 0.0, "agent_version": "1", "created_at": opened})
    for table, rows in out.items():
        for j in range(0, len(rows), 2000):
            s.insert(table, rows[j:j + 2000])
    return out


def confirmed(w):
    """The same world after a reviewer has read every held case and confirmed what the rules said: only then is a fix drafted for it."""
    from core import review
    for c in w.store.select("cases", {"state": "review"}):
        if (w.verdict(c["case_id"]) or {}).get("verdict") not in (None, "unresolved"):
            review.review(w.store, w.cfg, w.platform, c["case_id"], "reviewer@example.invalid", "confirmed", "Read the evidence, and it holds.")
    return w
