"""What Arbiter learns, and how. Nothing here changes a rule or a prompt by itself.

Learned freely, from every case a person confirmed or a fix proved in real use:

* **Priors** per domain: how often each cause turns out to be the truth.
* **Likelihoods**: how often each experiment outcome is seen under each cause.
  FRIDAY's belief blends these counts with its design-time table.
* **Calibration** per agent: when an agent says 0.9, how often is it right?
  FRIDAY caps a finding whose confidence runs ahead of the agent's record.
* **Playbooks**: for a kind of case, which experiment settled it. FRIDAY runs
  that experiment first next time.
* **Lessons**: the signature of every overturned verdict. A new case with the
  same signature goes to a person, whatever the rules say.

Proposed, replayed on past cases, and applied only when an admin approves:

* Changes to thresholds the verdict rules depend on.

Memory holds counts, identifiers and signatures. It holds no question, answer or name.
"""
from __future__ import annotations

from collections import defaultdict

from board import messages
from core import reasoning, util
from core.log import activity, set_setting, setting

ACTOR = "friday"
MEMORY_VERSION = 2          # raise it when the variables or the meaning of the counts change: memory is then rebuilt from the cases
COUNTED = ("prior", "likelihood", "calibration", "playbook", "lesson", "absorbed")      # everything `absorb` writes
CONFIRMED = ("handed_off", "watching", "confirmed")


def _get(store, kind: str, scope: str, default):
    row = store.get("memory", f"{kind}:{scope}")
    return row["value"] if row else default


def _put(store, kind: str, scope: str, value, weight: float = 0.0) -> None:
    store.upsert("memory", {"memory_id": f"{kind}:{scope}", "kind": kind, "scope": scope, "value": value, "weight": float(weight), "updated_at": util.iso()})


def load(store) -> dict:
    """The counts FRIDAY's belief blends with its design-time table."""
    out = {"prior": {}, "likelihood": {}}
    for row in store.select("memory", {"kind": ("in", ["prior", "likelihood"])}):
        out[row["kind"]][row["scope"]] = row["value"]
    return out


def truth_for(store, case: dict) -> tuple[str, str] | None:
    """The cause a person or the world confirmed for a case: (hypothesis, how we know). None when nobody has."""
    from core import approvals
    v = approvals.current_verdict(store, case["case_id"])
    if not v or case.get("planted"):
        return None
    h = reasoning.hypothesis_of(v["verdict"], v["sub_cause"])
    if v["reviewer"] and v["review_outcome"] == "confirmed":
        return h, "reviewer"
    for f in store.select("fixes", {"case_id": case["case_id"]}):
        if f["state"] == "confirmed" and (f.get("watch_result") or {}).get("helped") is True and f["type"] not in ("reply", "follow_up"):
            return h, "fix_confirmed"
    return None


def implied(finding: dict) -> list[str] | None:
    """The hypotheses a finding commits its agent to. Used to score the agent against the confirmed truth."""
    c, v = finding["claim"], finding["value"] or {}
    if c == "answer_incorrect":
        return reasoning.WRONG_NUMBER + ["ai_wrong:should_have_asked"]
    if c == "answer_correct":
        return ["data_wrong", "belief_wrong", "org_disagrees", "no_fault"]
    if c == "context_cause" and v.get("sub_cause"):
        return ["ai_wrong:" + v["sub_cause"]]
    if c == "source_unhealthy":
        return ["data_wrong"]
    if c == "sql_diff" and v.get("kind") in reasoning.SQL_CAUSES:
        return ["ai_wrong:" + reasoning.SQL_CAUSES[v["kind"]]]
    if c == "unit_or_scale_mismatch" and v.get("stated") == "wrong":
        return ["ai_wrong:presentation_error"]
    if c in ("context_lost", "context_overcarried"):
        return ["ai_wrong:lost_context"]
    if c == "deep_dive" and v.get("outcome") == "supports":
        return [v.get("hypothesis")]
    if c == "dual_definition":
        return ["org_disagrees"]
    return None


def signature(outcomes: dict) -> str:
    keep = ("status", "verifier", "forensic", "context", "units", "reconcile", "definition", "repair", "variation", "cause", "source", "definitions", "expectation", "split")
    return "|".join(f"{k}={outcomes[k]}" for k in keep if k in outcomes)


def absorb(store, cfg, case_id: str, quiet: bool = False) -> dict | None:
    """Fold one confirmed case into memory. Safe to call again: a case is counted once, and re-counted if its truth changes."""
    case = store.get("cases", case_id)
    known = truth_for(store, case) if case else None
    if not known:
        return None
    truth, how = known
    before = _get(store, "absorbed", case_id, None)
    findings = store.select("findings", {"case_id": case_id}, order="created_at asc")
    outcomes = reasoning.observe(findings, store.get("turns", case["turn_id"]))       # a turn past retention settles nothing
    record = {"truth": truth, "domain": case["domain"] or "*", "outcomes": outcomes,
              "agents": {f["finding_id"]: [f["agent"], round(f["confidence"], 2), truth in (implied(f) or [])] for f in findings if implied(f)}}
    if before == record:
        return None
    for sign, rec in ((-1, before), (1, record)):
        if not rec:
            continue
        for scope in {rec["domain"], "*"}:
            prior = _get(store, "prior", scope, {})
            prior[rec["truth"]] = max(0, prior.get(rec["truth"], 0) + sign)
            _put(store, "prior", scope, prior, sum(prior.values()))
        for variable, outcome in rec["outcomes"].items():
            table = _get(store, "likelihood", variable, {})
            cell = table.setdefault(outcome, {})
            cell[rec["truth"]] = max(0, cell.get(rec["truth"], 0) + sign)
            _put(store, "likelihood", variable, table, sum(sum(c.values()) for c in table.values()))
        per_agent = defaultdict(list)
        for agent, conf, hit in rec["agents"].values():
            per_agent[agent].append((conf, hit))
        for agent, rows in per_agent.items():
            cal = _get(store, "calibration", agent, {"n": 0, "hits": 0, "brier": 0.0, "bins": {}})
            for conf, hit in rows:
                b = cal["bins"].setdefault(f"{min(0.9, int(conf * 10) / 10):.1f}", [0, 0])
                b[0], b[1] = max(0, b[0] + sign * int(hit)), max(0, b[1] + sign)
                cal["n"], cal["hits"] = max(0, cal["n"] + sign), max(0, cal["hits"] + sign * int(hit))
                cal["brier"] = max(0.0, cal["brier"] + sign * (conf - int(hit)) ** 2)
            _put(store, "calibration", agent, cal, cal["n"])
    # Which experiment settled it: the step that removed the most uncertainty.
    steps = store.select("beliefs", {"case_id": case_id}, order="step asc")
    drops = [(steps[i - 1]["entropy"] - s["entropy"], s["after"]) for i, s in enumerate(steps) if i and s["after"] in reasoning.EXPERIMENTS]
    if drops and not before:
        key = f"{case['domain'] or '*'}|{case['trigger']}|{outcomes.get('status', 'ok')}"
        book = _get(store, "playbook", key, {"n": 0, "decisive": {}, "truth": {}})
        book["n"] += 1
        decisive = max(drops)[1]
        book["decisive"][decisive] = book["decisive"].get(decisive, 0) + 1
        book["truth"][truth] = book["truth"].get(truth, 0) + 1
        _put(store, "playbook", key, book, book["n"])
    overturned = [v for v in store.select("verdicts", {"case_id": case_id}) if v["review_outcome"] == "overturned"]
    if overturned and how == "reviewer":
        was = overturned[-1]
        _put(store, "lesson", signature(outcomes) or case_id, {"rule": was["rule"], "said": reasoning.hypothesis_of(was["verdict"], was["sub_cause"]), "truth": truth,
                                                              "cases": sorted(set(_get(store, "lesson", signature(outcomes) or case_id, {}).get("cases", []) + [case_id]))[:20]}, 1.0)
    _put(store, "absorbed", case_id, record, 1.0)
    if quiet:           # a rebuild says so once, not once per case
        return record
    n = sum(_get(store, "prior", "*", {}).values())
    messages.post(store, case_id, ACTOR, "all", "learn", {"what": "overturned verdict" if overturned else "confirmed case", "scope": case["domain"] or "all domains", "truth": truth, "n": n, "source": how})
    activity(store, ACTOR, "memory.absorbed", case_id, {"truth": truth, "source": how})
    return record


def sweep(store, cfg) -> dict:
    """Absorb every confirmed case not yet absorbed, then look for proposals. Run after reviews and nightly."""
    upgrade(store, cfg)
    done = 0
    for case in store.select("cases"):
        if absorb(store, cfg, case["case_id"]):
            done += 1
    return {"absorbed": done, "proposals": propose(store, cfg), "memory": store.count("memory")}


def upgrade(store, cfg) -> int | None:
    """Rebuild memory when it was counted by older code. Older counts hold causes that were counted twice, so they are
    never carried over: the stored cases are counted again. None when memory is already current. Safe to run again after a stop."""
    if (setting(store, "memory.version", None) or 0) >= MEMORY_VERSION:
        return None
    n = rebuild(store, cfg) if store.count("memory", {"kind": "absorbed"}) else 0
    set_setting(store, "memory.version", MEMORY_VERSION, ACTOR)
    return n


def rebuild(store, cfg) -> int:
    """Forget every count and learn again from the cases themselves. A case whose turn is past retention still counts
    its truth; the experiments it no longer holds are not counted. Returns how many cases were learned from."""
    store.delete("memory", {"kind": ("in", list(COUNTED))})
    n = sum(1 for case in store.select("cases", order="opened_at asc") if absorb(store, cfg, case["case_id"], quiet=True))
    activity(store, ACTOR, "memory.rebuilt", "memory", {"cases": n, "version": MEMORY_VERSION})
    return n


def ceiling(store, agent: str, minimum: int = 8) -> float | None:
    """The confidence an agent has earned: its hit rate so far, with a small allowance. None until there is a record."""
    cal = _get(store, "calibration", agent, None)
    if not cal or cal["n"] < minimum:
        return None
    return min(0.99, cal["hits"] / cal["n"] + 0.1)


def playbook(store, case: dict, status: str) -> str | None:
    book = _get(store, "playbook", f"{case['domain'] or '*'}|{case['trigger']}|{status}", None)
    if not book or book["n"] < 2:
        return None
    agent, n = max(book["decisive"].items(), key=lambda kv: kv[1])
    return agent if n >= 2 else None


def lesson_for(store, outcomes: dict, said: str) -> dict | None:
    row = _get(store, "lesson", signature(outcomes), None)
    return row if row and row["said"] == said and row["truth"] != said else None


# ---- proposals: changes a person must approve ----------------------------------------------------
def propose(store, cfg) -> int:
    """Look for a threshold change the record supports. Each proposal carries its replay on past cases."""
    made = 0
    reviewed = [v for v in store.select("verdicts") if v["reviewer"] and v["rule"] not in ("human_review",)]
    threshold = cfg.threshold("review_confidence", 0.7)
    # Verdicts that skipped review (confidence at or above the threshold) and were later overturned on a second look.
    escaped = [v for v in reviewed if v["review_outcome"] == "overturned" and v["confidence"] >= threshold]
    if len(escaped) >= 2:
        target = round(min(0.95, max(v["confidence"] for v in escaped) + 0.01), 2)
        every = [v for v in store.select("verdicts") if v["rule"] not in ("human_review", "binding_precedent", "known_pattern")]
        replay = {"cases": len(every), "extra_reviews": sum(1 for v in every if threshold <= v["confidence"] < target),
                  "overturns_caught": sum(1 for v in escaped if v["confidence"] < target), "overturns_seen": len(escaped)}
        made += _propose(store, "threshold", "review_confidence", {"from": threshold, "to": target}, {"escaped_overturns": [v["case_id"] for v in escaped][:10]}, replay)
    by_rule = defaultdict(lambda: [0, 0])
    for v in reviewed:
        by_rule[v["rule"]][0] += 1
        by_rule[v["rule"]][1] += v["review_outcome"] == "overturned"
    for rule, (n, bad) in by_rule.items():
        if n >= 4 and bad / n >= cfg.threshold("overturn_alarm", 0.2):
            made += _propose(store, "rule_review", rule, {"always_review": True}, {"reviewed": n, "overturned": bad},
                             {"cases": n, "extra_reviews": sum(1 for v in store.select("verdicts", {"rule": rule}) if not v["reviewer"]), "overturns_caught": bad, "overturns_seen": bad})
    return made


def _propose(store, kind: str, target: str, change: dict, evidence: dict, replay: dict) -> int:
    for p in store.select("proposals", {"kind": kind, "target": target}):
        if p["state"] == "proposed" or (p["change"] == change and p["state"] in ("approved", "rejected")):
            return 0
    pid = util.new_id("prop")
    store.insert("proposals", {"proposal_id": pid, "kind": kind, "target": target, "change": change, "evidence": evidence, "replay": replay, "state": "proposed",
                               "proposed_by": ACTOR, "decided_by": None, "reason": None, "created_at": util.iso(), "decided_at": None})
    messages.post(store, None, ACTOR, "admin", "learn", {"what": "proposal", "scope": target, "n": replay.get("cases", 0)})
    activity(store, ACTOR, "proposal.made", pid, {"kind": kind, "target": target, "change": change})
    return 1


def decide_proposal(store, cfg, proposal_id: str, by: str, approve: bool, reason: str) -> dict:
    p = store.get("proposals", proposal_id)
    if not p or p["state"] != "proposed":
        raise ValueError("this proposal is not waiting for a decision")
    if len((reason or "").strip()) < 10:
        raise ValueError("a written reason of at least 10 characters is required")
    if approve:
        from core import evals              # no change to how verdicts are reached ships without a scorecard
        evals.freeze(store, cfg)
        held = list(setting(store, "rules.always_review", []) or [])
        candidate = evals.run(store, cfg, f"Proposal: {p['kind']} {p['target']}", proposal_id,
                              threshold=p["change"]["to"] if p["kind"] == "threshold" and p["target"] == "review_confidence" else None,
                              review_rules=sorted(set(held) | {p["target"]}) if p["kind"] == "rule_review" else None, by=by)
        if not candidate["passed"]:
            raise ValueError("this change fails the evaluation and cannot be approved: " + "; ".join(candidate["reasons"]))
        if p["kind"] == "threshold":
            over = setting(store, "thresholds", {}) or {}
            over[p["target"]] = p["change"]["to"]
            set_setting(store, "thresholds", over, by)
        elif p["kind"] == "rule_review":
            rules = setting(store, "rules.always_review", []) or []
            set_setting(store, "rules.always_review", sorted(set(rules) | {p["target"]}), by)
    store.update("proposals", {"proposal_id": proposal_id}, {"state": "approved" if approve else "rejected", "decided_by": by, "reason": reason.strip(), "decided_at": util.iso()})
    activity(store, by, "proposal.approved" if approve else "proposal.rejected", proposal_id, {"kind": p["kind"], "target": p["target"], "reason": reason.strip()})
    return store.get("proposals", proposal_id)
