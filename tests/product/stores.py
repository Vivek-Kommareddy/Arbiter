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
            if (c := out["cases"][-1])["closed_at"]:
                c["closed_at"] = max(c["closed_at"], out["verdicts"][-1]["created_at"])         # no case is closed before its verdict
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


def corrected(w):
    """The same world after people took back what the rules said: a cause replaced by another, by "not settled" and by a verdict that is
    no cause, a case closed without action, one nobody could settle confirmed as such, and a second look that disagreed."""
    from core import review
    left = [("overturned", "data_wrong", None), ("overturned", "unresolved", None), ("overturned", "ai_wrong", "wrong_source"), ("closed_no_action", None, None), ("overturned", "org_disagrees", None)]
    for c in w.store.select("cases", {"state": "review"}, order="case_id asc"):
        now = w.verdict(c["case_id"])
        it = ("confirmed", None, None) if now["verdict"] == "unresolved" else next((r for r in left if (r[1], r[2]) != (now["verdict"], now["sub_cause"])), None)
        if it in left:
            left.remove(it)
        if it:
            review.review(w.store, w.cfg, w.platform, c["case_id"], "reviewer@example.invalid", it[0], "Read the evidence, and this is so.", it[1], it[2])
    assert not left
    return w


def accident(w):
    """What is there only when something went wrong: a changed line of the log that the daily check found, everything stopped, records that disagree."""
    from core import approvals, controls, seal
    from core.log import set_setting
    s = w.store
    controls.set_stop(s, True, "admin@example.invalid", "Something is wrong with the log.")
    seal.seal(s, w.base, settle_minutes=-1)
    s._run("DROP TRIGGER IF EXISTS activity_log_no_update", [])
    s._run("UPDATE activity_log SET actor = 'somebody' WHERE activity_id = (SELECT activity_id FROM activity_log ORDER BY time LIMIT 1)", [])
    seal.verify_audit(s, w.base)
    set_setting(s, "reconcile.last", {"at": s.select("alerts", limit=1)[0]["time"], "repaired": {"case_without_work": 1}, "broken": {"fix_without_approval": ["fix_1"]}}, "test")
    approvals._change_policy(s, w.cfg, "ontology_page", lambda policy: {**policy, "mode": "auto"}, "admin@example.invalid")
    assert approvals.suspend(s, w.cfg, "ontology_page", "a verdict was overturned by a reviewer", "case_1")
    approvals.alert(s, "budget", "The budget for reruns is spent for today.")
    return w


def everything_ran(w):
    """A world in which each thing a page can show has happened once: fixes approved, sent, rolled back and watched to their end, every job run."""
    import json
    from pathlib import Path

    from core import approvals, evals
    from core.log import set_setting
    from jobs.run import job
    s, who = w.store, "approver@example.invalid"
    for c in s.select("cases", {"state": "prove"}, order="case_id asc", limit=12):
        w.approve_all(c["case_id"])
    for f in s.select("findings", {"claim": "answer_incorrect"}, limit=3):           # how the gap divides over the parts of the query: no labelled question of this set comes to that
        s.insert("findings", [{**f, "finding_id": f"{f['finding_id']}_{part}", "agent": "repairer", "claim": "gap_part", "value": {"part": part, "share": share}} for part, share in (("window", 0.75), ("unexplained", 0.25))])
    for name in ("all", "reconcile", "seal"):
        job(name, s, w.base)
    evals.nightly(s, w.cfg)
    set_setting(s, "loadtest.last", json.loads((Path(__file__).resolve().parents[2] / "docs/loadtest-result.json").read_text()), "test")
    sent = s.select("fixes", {"state": ("in", ["watching", "handed_off"]), "type": ("in", ["ontology_page", "agent_instruction"])}, order="fix_id asc")
    for f, helped in zip(sent, (True, False, None)):
        s.update("fixes", {"fix_id": f["fix_id"]}, {"state": "confirmed", "watch_until": util.ago(days=1), "watch_result": {"helped": helped, "verdict": "helped" if helped else "harmed" if helped is False else "inconclusive", "note": "counted", "before": 0.5, "after": 0.25, "final": True, "change": -0.25, "low": -0.5, "high": 0.1, "useful": 0.1, "no_use": False, "controlled": True,
                                                                                                                "turns_before": 8, "turns_after": 8, "silent_after": 2, "control_before": 0.5, "control_after": 0.5, "compared_with": "workspace", "other_fixes": 0, "look": 1}})
    if len(sent) > 3:
        approvals.rollback(s, w.cfg, w.platform, sent[3]["fix_id"], who, "It was not what we meant.")
    return w


def scenarios(n: int, seed: int, only=()):
    """(family, what was planted, its store) for `n` scenarios of each family of invented questions: one case each, worked to its end
    with reruns off and on by turns, and confirmed by a person where the rules asked for one. The store is closed when you ask for the next."""
    from core import review
    from fixtures.foundry import families, harness
    for name in only or families.everything():
        for i, s in enumerate(families.drawn(name, n, seed)):
            r = harness.run(s, reruns=bool(i % 2), keep=True)
            st = r.detail["store"]
            for c in st.select("cases", {"state": "review"}):
                if ((st.select("verdicts", {"case_id": c["case_id"], "superseded": False}) or [{}])[0]).get("verdict") not in (None, "unresolved"):
                    review.review(st, harness.base(), r.detail["platform"], c["case_id"], "reviewer@example.invalid", "confirmed", "Read the evidence, and it holds.")
            yield name, r, st
            st._db.close()


def confirmed(w):
    """With reruns off, as Arbiter ships, a case whose cause no experiment could show waits for a person. Here a reviewer has confirmed
    each of them, so that the drafts exist as they do on the first day in a workspace."""
    from core import pipeline
    for c in w.store.select("cases", {"state": "review"}, order="case_id asc"):
        if c["cause"] not in (None, "unresolved"):
            pipeline.review(w.store, w.base, w.platform, c["case_id"], "rev@example.invalid", "confirmed", "I read the evidence and agree with it.")
    return w
