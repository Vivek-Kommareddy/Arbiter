"""What keeps Arbiter working between cases.

Champion and challenger, the failure forecast, value accounting, the pulse and
safe mode, and the known-issue lookup.
"""
from __future__ import annotations

from core import approvals, controls, util
from core.config import effective
from core.log import activity, setting
from rules import engine


# ---- champion and challenger -----------------------------------------------------
def champion_challenger(store, challenger: dict, champion: dict | None = None) -> dict:
    """Run a new rule set silently on past cases with known verdicts before it replaces the current one."""
    champion = champion or engine.active_rules(store)
    truth = {}
    for v in store.select("verdicts", order="created_at asc"):
        if v["rule"] == "human_review":
            truth[v["case_id"]] = v["verdict"]                      # a person overturned the rules
        elif v["review_outcome"] == "confirmed" and v["case_id"] not in truth:
            truth[v["case_id"]] = v["verdict"]                      # a person agreed with the rules
    out = {"cases": len(truth), "champion": {"version": champion.get("version"), "agree": 0}, "challenger": {"version": challenger.get("version"), "agree": 0}, "changed": []}
    for case_id, known in truth.items():
        findings = store.select("findings", {"case_id": case_id}, order="created_at asc")
        a, b = engine.decide(findings, champion)["verdict"], engine.decide(findings, challenger)["verdict"]
        out["champion"]["agree"] += a == known
        out["challenger"]["agree"] += b == known
        if a != b:
            out["changed"].append({"case_id": case_id, "known": known, "champion": a, "challenger": b})
    for side in ("champion", "challenger"):
        out[side]["rate"] = util.share(out[side]["agree"], len(truth)) or 0.0
    out["promote"] = len(truth) >= 10 and out["challenger"]["rate"] > out["champion"]["rate"]
    activity(store, "auditor", "challenger.run", str(challenger.get("version")), {k: out[k] for k in ("cases", "champion", "challenger", "promote")})
    return out


# ---- failure forecast ------------------------------------------------------------
def forecast(store, cfg, platform) -> list[dict]:
    """Which domains are likely to fail next: the trust trend, recent changes and planned data changes."""
    planned = setting(store, "planned_changes", []) or []
    latest: dict[str, dict] = {}
    for r in store.select("asset_trust", order="computed_at asc"):
        latest[r["asset"]] = r
    recent = platform.changes(util.ago(days=7))
    by_domain: dict[str, dict] = {}
    for r in latest.values():
        d = by_domain.setdefault(r["domain"] or "unknown", {"domain": r["domain"] or "unknown", "assets": 0, "trend": 0.0, "trust": 0.0, "recent_changes": 0, "planned_changes": 0})
        d["assets"] += 1
        d["trend"] += r["trend"] or 0
        d["trust"] += r["trust"] or 0
        d["recent_changes"] += sum(1 for c in recent if c["asset"] == r["asset"] and c.get("change_type") != "data_update")
        d["planned_changes"] += sum(1 for p in planned if p.get("asset") == r["asset"])
    out = []
    for d in by_domain.values():
        d["trend"], d["trust"] = util.share(d["trend"], d["assets"]), util.share(d["trust"], d["assets"])
        risk = max(0.0, -d["trend"]) * 2.5 + (1 - d["trust"]) * 0.6 + 0.18 * d["recent_changes"] + 0.22 * d["planned_changes"]
        d["risk"] = round(min(1.0, risk), 3)
        d["level"] = "high" if d["risk"] >= 0.6 else "medium" if d["risk"] >= 0.35 else "low"
        out.append(d)
    return sorted(out, key=lambda d: -d["risk"])


# ---- value accounting ------------------------------------------------------------
def value(store, cfg, days: int = 30) -> dict:
    """What Arbiter did for the people who ask, all of it over the same `days`. What is counted is what was really sent or
    settled: a notice that waits, a verdict a person still has to read and a planted case count for nothing."""
    since = util.ago(days=days)
    asked = store.asked(since, [])[0]
    spend = store.total("activity_log", "cost", {"time": (">=", since), "cost": (">", 0)})
    notices = store.select("recalls", {"notified_at": (">=", since), "state": ("in", ["notified", "acknowledged"])}, columns=["state"])
    settled = {c["case_id"] for c in store.select("cases", {"state": ("in", ["close", "learn"]), "planted": False, "closed_at": (">=", since)}, columns=["case_id"])}
    verdicts = store.select("verdicts", {"superseded": False, "created_at": (">=", since), "reviewer": None, "verdict": ("!=", "unresolved")}, columns=["case_id"])
    trusted, valued = asked["trusted"], asked["valued"]
    read = sum(1 for r in notices if r["state"] == "acknowledged")
    return {"days": days, "turns": asked["n"], "trusted_answers": trusted, "spend": round(spend, 2),
            "cost_per_trusted_answer": round(spend / trusted, 4) if trusted else None,
            "recall_notices_sent": len(notices), "recall_notices_read": read,
            "decisions_protected": len(notices),        # the old name of the same figure
            "recalls_pending": store.count("recalls", {"state": "awaiting_signoff"}),
            "settled_without_analyst": len({v["case_id"] for v in verdicts} & settled), "valued_answers": valued}


# ---- pulse and safe mode ---------------------------------------------------------
def pulse(store, cfg, platform) -> dict:
    """The system reports its own health. If a dependency breaks it falls back to read-only analytics."""
    cfg = effective(cfg, store)
    checks = {}
    for kind, critical in (("traces", True), ("annotations", True), ("audit", False), ("table_changes", False)):
        loc = (cfg.get(f"sources.{kind}.location") or "").strip()
        if not loc:
            checks[f"source.{kind}"] = {"ok": not critical, "detail": "not attached", "critical": critical}
            continue
        try:
            checks[f"source.{kind}"] = {"ok": True, "detail": f"{store.count_source(loc):,} rows readable", "critical": critical}
        except Exception as e:
            checks[f"source.{kind}"] = {"ok": False, "detail": f"cannot read: {type(e).__name__}", "critical": critical}
    try:
        for name, c in platform.pulse().items():
            checks[f"platform.{name}"] = {**c, "critical": False}
    except Exception as e:
        checks["platform"] = {"ok": False, "detail": type(e).__name__, "critical": False}
    last = store.first("activity_log", {"action": "intake.run"}, order="time desc")
    age = (util.now() - util.parse_ts(last["time"])).total_seconds() / 3600 if last else None
    checks["intake.fresh"] = {"ok": age is not None and age < 26, "detail": "never run" if age is None else f"last run {age:.1f} hours ago", "critical": False}
    broken = [k for k, c in checks.items() if c.get("critical") and not c["ok"]]
    was = controls.safe_mode(store)
    if broken and not was:
        controls.set_safe_mode(store, True, "pulse", "a dependency is broken: " + ", ".join(broken))
        approvals.alert(store, "safe_mode", "Safe mode is on: " + ", ".join(broken) + ". Outbound actions and reruns are stopped.")
    elif not broken and was and (setting(store, "safe_mode", {}) or {}).get("by") == "pulse":
        controls.set_safe_mode(store, False, "pulse", "dependencies recovered")
    return {"ok": not broken, "safe_mode": controls.safe_mode(store), "stopped": controls.stopped(store), "checks": checks,
            "spent_today": controls.spent_today(store), "spend_cap": cfg.get("budget.rerun_spend_cap_per_day")}


# ---- known-issue lookup ----------------------------------------------------------
def known_issue(store, cfg, question: str) -> dict:
    """Does a question match an open problem? A small tool Genie One may call; its use is measured in traces. It says what
    is on record and no more: that an owner was told only when an incident was sent."""
    from core import privacy
    key = privacy.key(question)
    best, score = None, 0.0
    # The exact question first: it is found without reading every case.
    exact = [c for c in store.select("cases", {"pattern_key": key, "planted": False}) if _is_issue(c)] if key else []
    if exact:
        best, score = max(exact, key=lambda c: c["updated_at"] or ""), 1.0
    else:
        recent, columns = {"planted": False, "updated_at": (">=", util.ago(days=ALIKE_DAYS))}, ["case_id", "pattern_key", "cause", "state"]
        alike = store.select("cases", {**recent, "cause": "ai_wrong", "state": ("!=", "learn")}, columns=columns) + store.select("cases", {**recent, "cause": ("in", [c for c in ISSUE if c != "ai_wrong"])}, columns=columns)
        for c in alike:
            if _is_issue(c) and c["pattern_key"]:
                s = util.similarity(c["pattern_key"], key)
                if s > score:
                    best, score = c, s
    found = bool(best) and score >= cfg.threshold("region_similarity") + 0.15
    activity(store, "known_issue", "known_issue.lookup", "", {"matched": found})
    if not found:
        return {"known_issue": False}
    kind, told = ISSUE[best["cause"]]
    sent = kind and store.count("fixes", {"case_id": best["case_id"], "type": ("in", list(kind)), "state": ("in", ["handed_off", "watching", "confirmed"])})
    return {"known_issue": True, "kind": best["cause"], "case_id": best["case_id"], "match": round(score, 2), "advice": ADVICE[best["cause"]] + (told if sent else "")}


ALIKE_DAYS = 180        # a question that is only alike is compared with the problems of half a year; the same question with all there are
# cause -> (the types of fix that make the second sentence true, that sentence)
ISSUE = {"ai_wrong": (("ontology_page", "agent_instruction", "clarification_rule"), " A correction has been sent."), "data_wrong": (("data_incident",), " Its owner has been told."), "org_disagrees": ((), "")}
ADVICE = {"ai_wrong": "Something went wrong with the answer to a question like this. Check the figure before you use it.",
          "data_wrong": "The data behind this question was found not to be right.",
          "org_disagrees": "Teams define this metric differently. Say which definition you are using."}


def _is_issue(c: dict) -> bool:
    return c["cause"] in ISSUE and not (c["state"] == "learn" and c["cause"] == "ai_wrong")
