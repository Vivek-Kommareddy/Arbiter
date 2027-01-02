"""Read models for the agent board, FRIDAY's console and the learning pages."""
from __future__ import annotations

from collections import Counter, defaultdict

from agents.friday import agent as friday
from app.backend import exchange, learned
from app.backend.labels import LABELS
from board import messages
from core import dossier, llm, reasoning
from core.log import setting

AGENT_ORDER = ["friday", "context_keeper", "access_steward", "reader", "forensic", "tracer", "verifier", "lineage", "reconciler", "diagnoser", "repairer", "sceptic", "analyst", "hunter"]


def _msg(m: dict, found: dict | None = None) -> dict:
    """A message as a person reads it. A report says what was found, in figures, from the agent's typed findings."""
    out = {**m, "text": messages.render(m) if m["kind"] == "report" else exchange.says(m, (found or {}).get((m["case_id"], "diagnoser"), ()))}
    if m["kind"] == "report" and found is not None:
        claims = set((m.get("payload") or {}).get("claims") or [])
        mine = [f for f in found.get((m["case_id"], m["sender"]), []) if f["claim"] in claims]
        among = [f for (case, _), of in found.items() if case == m["case_id"] for f in of]
        lines = [dossier.describe(f, among) for f in mine if f["claim"] != "experiment"]
        trials = [dossier.trial(f["value"] or {}) for f in mine if f["claim"] == "experiment"]
        if lines or trials:
            out["text"] = " ".join(lines) or f"{dossier.many(len(trials), 'trial')}."
            out["trials"] = trials
    return out


def _found(store, case_ids) -> dict:
    out: dict = {}
    ids = [c for c in case_ids if c]
    for f in store.select("findings", {"case_id": ("in", ids)}, order="created_at asc") if ids else []:
        out.setdefault((f["case_id"], f["agent"]), []).append(f)
    return out


def board(store, case_id: str | None = None, limit: int = 150) -> dict:
    """The conversation between agents. One case's thread, or the latest traffic across all cases."""
    if case_id:
        rows = store.select("messages", {"case_id": case_id}, order="seq asc")
    else:
        rows = list(reversed(store.select("messages", order="time desc", limit=limit)))
    cases = {}
    for cid in {r["case_id"] for r in rows if r["case_id"]}:
        c = store.get("cases", cid)
        if c:
            cases[cid] = {"state": c["state"], "cause": c["cause"], "sub_cause": c["sub_cause"], "domain": c["domain"], "priority": c["priority"]}
    threads = Counter(r["case_id"] for r in store.select("messages", columns=["case_id"]) if r["case_id"])
    latest = {}
    for r in store.select("messages", {"kind": "handoff"}, order="time desc", limit=80):
        latest.setdefault(r["case_id"], r)
    deep = {r["case_id"] for r in store.select("messages", {"kind": "dispatch", "recipient": "analyst"}, columns=["case_id"])}
    found = _found(store, {r["case_id"] for r in rows if r["kind"] == "report"})
    return {"messages": [_msg(r, found) for r in rows], "cases": cases, "kinds": messages.KINDS,
            "threads": [{"case_id": cid, "messages": threads[cid], "time": h["time"], "steps": h["payload"].get("steps"), "cost": h["payload"].get("cost"),
                         "hold": h["payload"].get("hold") or [], "deep": cid in deep, **(cases.get(cid) or _case(store, cid))} for cid, h in latest.items()],
            "totals": {"messages": sum(threads.values()), "investigations": len(threads)}, "live": exchange.live(store)}


def _case(store, cid):
    c = store.get("cases", cid) or {}
    return {"state": c.get("state"), "cause": c.get("cause"), "sub_cause": c.get("sub_cause"), "domain": c.get("domain"), "priority": c.get("priority")}


def investigation(store, case_id: str, restricted_store=None) -> dict:
    """Everything FRIDAY did on one case: the thread, how its belief moved, the deep dive and any guardrail events."""
    beliefs = store.select("beliefs", {"case_id": case_id}, order="step asc")
    final = beliefs[-1]["posterior"] if beliefs else {}
    lead = [h for h, _ in sorted(final.items(), key=lambda kv: -kv[1])[:4]]
    found = _found(store, [case_id])
    rows = store.select("messages", {"case_id": case_id}, order="seq asc")
    out = {"messages": [_msg(m, found) for m in rows], "story": exchange.story(rows, beliefs, store.select("findings", {"case_id": case_id}, order="created_at asc")),
           "beliefs": [{"step": b["step"], "after": b["after"], "entropy": b["entropy"], "top": b["top"], "posterior": b["posterior"]} for b in beliefs],
           "lead": lead, "hypotheses": reasoning.HYPOTHESES,
           "deep_dive": [f["value"] for f in store.select("findings", {"case_id": case_id, "claim": "deep_dive"}, order="created_at asc")],
           "guard": store.select("guard_events", {"case_id": case_id}, order="time asc"),
           "hold": friday.must_review(store, case_id), "notes": None}
    if restricted_store is not None:      # model-written reasoning: for people with reviewer rights, never for agents
        out["notes"] = [{k: d[k] for k in ("agent", "model", "purpose", "narrative", "screened", "cost", "time")}
                        for d in restricted_store.select("deliberations", {"case_id": case_id}, order="time asc")]
    return out


def console(store, cfg) -> dict:
    """FRIDAY's console: the roster with charters, health and calibration, and what the guardrails caught."""
    roster = []
    cals = {m["scope"]: m["value"] for m in store.select("memory", {"kind": "calibration"})}
    spend = defaultdict(float)
    for f in store.select("findings", columns=["agent", "cost"]):
        spend[f["agent"]] += f["cost"] or 0
    healths = friday.healths(store, AGENT_ORDER)
    for name in AGENT_ORDER:
        ch, h, cal = friday.charter(name), healths[name], cals.get(name)
        roster.append({"agent": name, "role": ch.get("role"), "claims": ch["claims"], "max_cost": ch["max_cost"], "reruns": ch.get("reruns", False),
                       "model": (llm.endpoint_for(cfg, name if name != "friday" else "brief") if ch.get("model") and cfg.flag("hosted_models") else None),
                       "may_call_model": bool(ch.get("model")), "identity": cfg.get(f"identities.{ch.get('identity')}") if isinstance(cfg.get(f"identities.{ch.get('identity')}"), str) else ch.get("identity"),
                       "built": name not in friday.ROSTER or friday.ROSTER[name].built, "state": h["state"], "strikes": h["strikes"], "runs": h["runs"], "violations": h["violations"], "reason": h["reason"], "spent": round(spend[name], 2),
                       "calibration": None if not cal or not cal["n"] else {"n": cal["n"], "hit_rate": round(cal["hits"] / cal["n"], 3), "brier": round(cal["brier"] / cal["n"], 3),
                                                                            "ceiling": friday.learning.ceiling(store, name),
                                                                            "bins": [{"confidence": float(k), "n": v[1], "hit_rate": round(v[0] / v[1], 3)} for k, v in sorted(cal["bins"].items()) if v[1]]}})
    worth = exchange.contribution(store)
    for r in roster:
        r["contribution"] = worth.get(r["agent"])
    handoffs = store.select("messages", {"kind": "handoff"})
    holds = Counter(h for m in handoffs for h in (m["payload"].get("hold") or []))
    skips = Counter(m["payload"].get("reason") for m in store.select("messages", {"kind": "skip"}))
    finals, drops = {}, []
    by_case = defaultdict(list)
    for b in store.select("beliefs", order="step asc"):
        by_case[b["case_id"]].append(b)
    for rows in by_case.values():
        drops.append(rows[0]["entropy"] - rows[-1]["entropy"])
        finals[rows[-1]["case_id"]] = max(rows[-1]["posterior"].values())
    gains = defaultdict(list)       # how much uncertainty each agent removes, measured
    for rows in by_case.values():
        for prev, b in zip(rows, rows[1:]):
            gains[b["after"]].append(prev["entropy"] - b["entropy"])
    n = len(handoffs) or 1
    calls = store.select("deliberations", columns=["agent", "model", "screened", "cost"])
    return {"roster": roster, "strikes_to_suspend": friday.CHARTERS.get("strikes_to_suspend", 3),
            "stats": {"investigations": len(handoffs), "held": sum(1 for m in handoffs if m["payload"].get("hold")), "avg_steps": round(sum(m["payload"].get("steps", 0) for m in handoffs) / n, 1),
                      "avg_cost": round(sum(m["payload"].get("cost", 0) for m in handoffs) / n, 2), "avg_bits_removed": round(sum(drops) / (len(drops) or 1), 2),
                      "consensus": store.count("messages", {"kind": "consensus"}), "dissent": store.count("messages", {"kind": "dissent"}),
                      "challenges": store.count("messages", {"kind": "challenge"}), "objections": store.count("messages", {"kind": "objection"}), "model_calls": len(calls), "model_rejected": sum(1 for c in calls if c["screened"]),
                      "certainty": sorted(round(v, 3) for v in finals.values())},
            "holds": [{"reason": k, "count": v} for k, v in holds.most_common()], "skips": [{"reason": k, "count": v} for k, v in skips.most_common()],
            "gain": [{"agent": a, "bits": round(sum(v) / len(v), 3), "runs": len(v), "cost": reasoning.EXPERIMENTS[a]["cost"]} for a, v in gains.items() if a in reasoning.EXPERIMENTS],
            "guard": store.select("guard_events", order="time desc", limit=60),
            "models": {"on": cfg.flag("hosted_models"), "endpoints": {k: (cfg.get(f"models.{k}") or "") for k in ("default", "analyst", "brief", "judge")}}}


def learning(store, cfg) -> dict:
    mem = defaultdict(list)
    for m in store.select("memory", order="weight desc"):
        mem[m["kind"]].append(m)
    priors = []
    for m in mem["prior"]:
        total = sum(m["value"].values()) or 1
        blended = reasoning.Belief({"prior": {m["scope"]: m["value"]}}, m["scope"]).prior
        priors.append({"domain": m["scope"], "cases": total, "counts": m["value"],
                       "shift": sorted(({"hypothesis": h, "design": round(reasoning.PRIOR[h] / sum(reasoning.PRIOR.values()), 3), "learned": round(blended[h], 3)} for h in reasoning.HYPOTHESES),
                                       key=lambda r: -abs(r["learned"] - r["design"]))[:5]})
    evidence = sum(sum(sum(c.values()) for c in m["value"].values()) for m in mem["likelihood"])
    absorbed = mem["absorbed"]
    truth = Counter(m["value"]["truth"] for m in absorbed)
    return {"counts": {"cases_learned_from": len(absorbed), "observations": evidence, "playbooks": len(mem["playbook"]), "lessons": len(mem["lesson"]),
                       "proposals_waiting": store.count("proposals", {"state": "proposed"})},
            "truths": [{"hypothesis": h, "count": n} for h, n in truth.most_common()],
            "priors": [{**p, "sentence": learned.prior_sentence(p)} for p in priors], "learned": learned.rows(store),
            "playbooks": [{"key": m["scope"], "cases": m["value"]["n"], "decisive": max(m["value"]["decisive"].items(), key=lambda kv: kv[1])[0],
                           "share": round(max(m["value"]["decisive"].values()) / m["value"]["n"], 2), "truth": max(m["value"]["truth"].items(), key=lambda kv: kv[1])[0]} for m in mem["playbook"]],
            "lessons": [{"signature": m["scope"], **m["value"], "updated_at": m["updated_at"]} for m in mem["lesson"]],
            "calibration": [{"agent": m["scope"], "n": m["value"]["n"], "hit_rate": round(m["value"]["hits"] / m["value"]["n"], 3) if m["value"]["n"] else None,
                             "brier": round(m["value"]["brier"] / m["value"]["n"], 3) if m["value"]["n"] else None,
                             "bins": [{"confidence": float(k), "n": v[1], "hit_rate": round(v[0] / v[1], 3)} for k, v in sorted(m["value"]["bins"].items()) if v[1]]} for m in mem["calibration"]],
            "proposals": [{**p, "sentence": proposal_sentence(p)} for p in store.select("proposals", order="created_at desc")],
            "recent": [_msg(m) for m in store.select("messages", {"kind": "learn"}, order="time desc", limit=20)],
            # What the nightly evaluation measured over time, and every event that changed what the system knows or how it decides.
            "trend": [{"time": r["time"], "n": r["metrics"].get("n"), "accuracy": r["metrics"].get("accuracy"), "review_rate": r["metrics"].get("review_rate"),
                       "escaped": r["metrics"].get("escaped"), "passed": r["passed"]}
                      for r in store.select("eval_runs", {"subject": "current"}, order="time asc") if (r["metrics"] or {}).get("n")][-40:],
            "changes": [{"time": a["time"], "actor": a["actor"], "action": a["action"], "subject": a["subject"],
                         "detail": {k: v for k, v in (a["detail"] or {}).items() if k in ("from", "to", "kind", "target", "reason", "agent", "rule", "action")}}
                        for a in store.select("activity_log", {"action": ("in", ["proposal.made", "proposal.approved", "proposal.rejected", "verdict.overturned",
                                                                                 "agent.reinstated", "agent.suspended", "approval_mode.changed"])}, order="time desc", limit=30)],
            "thresholds": {"review_confidence": cfg.threshold("review_confidence", 0.7)}}


def proposal_sentence(p: dict) -> str:
    """What would change if an admin approved, for every kind of proposal."""
    c, r = p["change"] or {}, p["replay"] or {}
    if p["kind"] == "rule_set":
        cases = f" On {r['cases']} labelled cases" if r.get("cases") else ""
        extra = r.get("extra_reviews") or 0
        seen = f"{cases} it would send {abs(extra)} {'more' if extra > 0 else 'fewer'} to a person." if cases and extra else f"{cases} it would send as many to a person." if cases else ""
        return f"{'Go back to' if c.get('back') else 'Decide with'} rule set {c.get('to')} instead of {c.get('from')}.{seen}"
    if p["kind"] == "metric_ruling":
        when = (f" from {c['effective_from'][:10]}" if c.get("effective_from") else "") + (f" until {c['expires_at'][:10]}" if c.get("expires_at") else "")
        if c.get("case_id"):
            return f"Settle which definition answers one exact question, the one of case {c['case_id'][5:13]}." + (f" It holds{when}." if when else "")
        return f"Settle what {dossier.W(c.get('metric'))} means{' in ' + dossier.W(c['domain']) if c.get('domain') else ' in every subject area'}{when}."
    if p["kind"] == "threshold":
        return f"Send a verdict to a person when its confidence is below {c.get('to')}, instead of {c.get('from')}."
    if p["kind"] == "rule_review":
        return f"Send every verdict of the rule \"{LABELS['rule'].get(p['target'], dossier.W(p['target']))}\" to a person."
    return f"Change {dossier.W(p['target'])}."


def _run_kind(run: dict) -> str:
    return {"current": "current", "what_if": "what_if", "evidence": "evidence"}.get(run["subject"], "proposal")


def quality(store, cfg) -> dict:
    """The labelled set, the latest scorecard, the history of runs, and what a different threshold would do."""
    from app.backend.product import rule_sets
    from core import evals
    from rules import engine
    items = store.select("eval_set")
    runs = store.select("eval_runs", order="time desc", limit=60)
    for r in runs:                                  # the per-case lists are for the gate, not for the browser
        r["metrics"] = {k: v for k, v in (r["metrics"] or {}).items() if k not in ("right_ids", "escaped_ids", "ids", "labels", "was_right", "was_safe")}
    current = next((r for r in runs if r["subject"] == "current"), None)
    threshold, asked = cfg.threshold("review_confidence", 0.7), setting(store, "evals.accept_asked", None) or {}        # written by jobs.run.ask_for_evidence, cleared by the job
    rules = engine.active_rules(store)
    sweep = []
    for t in (0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95):
        m = evals.score(items, rules, t, setting(store, "rules.always_review", []) or []) if items else None
        if m:
            sweep.append({"threshold": t, "review_rate": m["review_rate"], "escaped": m["escaped"], "accuracy": m["accuracy"], "current": abs(t - threshold) < 1e-9})
    labels, sources = Counter(i["label"] for i in items), Counter(i["source"] for i in items)
    return {
        "set": {"size": len(items), "min_items": evals.MIN_ITEMS, "labels": [{"label": k, "n": v} for k, v in labels.most_common()],
                "sources": [{"source": k, "n": v} for k, v in sources.most_common()], "newest": max((i["frozen_at"] for i in items), default=None)},
        "current": current and {"time": current["time"], "passed": current["passed"], "reasons": current["reasons"], "metrics": current["metrics"], "candidate": current["candidate"]},
        "history": [{"run_id": r["run_id"], "time": r["time"], "label": r["label"], "kind": _run_kind(r), "passed": r["passed"], "reasons": r["reasons"], "by": r["by"],
                     **{k: r["metrics"].get(k) for k in ("n", "accuracy", "cause_accuracy", "escaped", "review_rate", "calibration_error")}} for r in runs],
        "rule_sets": rule_sets(store), "evidence_asked": {"by": asked["by"], "at": asked.get("at")} if asked.get("by") else None, "may_go_back": bool((setting(store, "rules.active", None) or {}).get("previous")),
        "sweep": sweep, "threshold": threshold, "tolerance": evals.TOLERANCE,
    }
