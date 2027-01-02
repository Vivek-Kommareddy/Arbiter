"""What Arbiter learns, and how. Nothing here changes a rule or a prompt by itself.

Learned freely, from every case whose cause a person ruled on. The latest ruling by a person always wins, and a
ruling that is taken back is unlearned. A case dismissed without action, and one nobody could settle, teach nothing.
Neither does a fix that worked: it shows that the change was useful, not that the stated cause was right.

* **Priors** per domain: how often each cause turns out to be the truth.
* **Likelihoods**: how often each experiment outcome is seen under each cause.
  FRIDAY's belief blends these counts with its design-time table.
* **Calibration** per agent: when an agent says 0.9, how often is it right?
  FRIDAY caps a finding whose confidence runs ahead of the agent's record.
* **Playbooks**: for a kind of case, which experiment settled it. FRIDAY runs
  that experiment first next time.
* **Lessons**: the signature of every overturned verdict. A new case with the
  same signature goes to a person, whatever the rules say.

Proposed, scored on the labelled cases (core/evals.py), and applied only when an admin approves:

* `threshold`: the confidence a verdict needs to skip review. Up when wrong verdicts slip through, down when the
  random second looks show that people are checking more than they need to.
* `rule_review`: one rule under standing review.
* `rule_set`: another version of the verdict rules, or the way back to the shipped one.
* `metric_ruling`: a governance decision on a metric that is to settle every later dispute about it.

Memory holds counts, identifiers and signatures. It holds no question, answer or name.
"""
from __future__ import annotations

import threading
import time
import weakref
from collections import Counter, defaultdict

from board import messages
from core import intents, privacy, reasoning, stats, util
from core.log import activity, set_setting, setting

ACTOR = "friday"
MEMORY_VERSION = 4          # raise it when the variables or the meaning of the counts change: memory is then rebuilt from the cases
COUNTS = ("prior", "likelihood", "calibration", "playbook", "lesson")      # all of it is worked out from the `absorbed` rows, one per case
NOBODY = reasoning.hypothesis_of("unresolved", None)
DISMISSED, UNCLEAR = "closed_no_action", "verdict.ruling_unclear"
NOT_BY_RULES = ("human_review", "binding_precedent", "known_pattern")      # verdicts no threshold and no rule set decides
RECORD_SECONDS = 120        # how old the record of an agent may be that caps its confidence: it changes when a person rules, not within a case
ESCAPE_TARGET = 0.02        # share of verdicts that skip review and may be wrong; the owner sets thresholds.escape_target


def _get(store, kind: str, scope: str, default):
    row = store.get("memory", f"{kind}:{scope}")
    return row["value"] if row else default


def _row(kind: str, scope: str, value, weight: float) -> dict:
    return {"memory_id": f"{kind}:{scope}", "kind": kind, "scope": scope, "value": value, "weight": float(weight), "updated_at": util.iso()}


def _put(store, kind: str, scope: str, value, weight: float = 0.0) -> None:
    _records.held = None
    store.upsert("memory", _row(kind, scope, value, weight))


def load(store) -> dict:
    """The counts FRIDAY's belief blends with its design-time table. The records of the agents are read in the same
    statement and kept for the investigation that starts here: `ceiling` is asked for at every finding."""
    out = {"prior": {}, "likelihood": {}, "calibration": {}}
    for row in store.select("memory", {"kind": ("in", list(out))}):
        out[row["kind"]][row["scope"]] = row["value"]
    _records.held = (weakref.ref(store), time.monotonic(), out.pop("calibration"))
    return out


_records = threading.local()        # what this thread last read of the agents' records: (store, when, {agent: record})


def _record(store, agent: str) -> dict | None:
    of, at, held = getattr(_records, "held", None) or (lambda: None, 0.0, {})
    if of() is not store or time.monotonic() - at > RECORD_SECONDS:
        load(store)
        held = _records.held[2]
    return held.get(agent)


def last_ruled(store, case_id: str) -> dict | None:
    """The verdict of a case that a person ruled on last. A case that was opened again can have a newer one nobody has read."""
    rows = [v for v in store.select("verdicts", {"case_id": case_id}) if v["reviewer"] and v["review_outcome"]]
    return max(rows, key=lambda v: (v["reviewed_at"] or "", v["rule"] == "human_review", v["created_at"] or ""), default=None)


def ruling(store, case: dict, v: dict | None) -> tuple[str, str | None]:
    """What a person said about the cause of a case with their ruling on verdict `v`: (state, hypothesis).

    known: they confirmed this cause or replaced the verdict with it. undetermined: they named no cause, so whatever was
    learned from the case before is taken back. none: nobody has ruled."""
    if not v or case.get("planted") or not v["reviewer"] or not v["review_outcome"]:
        return "none", None
    if v["review_outcome"] != "confirmed" or _dismissed(store, case, v):
        return "undetermined", None
    if v["verdict"] == "unresolved" and not _checked_right(store, case, v):
        return "undetermined", None         # "we cannot tell" is not "nobody was at fault"
    return "known", reasoning.hypothesis_of(v["verdict"], v["sub_cause"])


def _dismissed(store, case: dict, verdict: dict) -> bool:
    """Was the case closed because it was not worth pursuing? core/review.py records that as `confirmed`, and only the closing
    note tells the two apart. The verdict is then marked, so the difference outlasts the note.

    A verdict that was confirmed after its fix had been rejected closes with the same note. What the person said is then not
    known: the case teaches nothing, the log says so, and the stored ruling stays as it is. A verdict a person wrote is a
    ruling, and so is one that a person confirmed on a second look after the case was closed."""
    noted = str(case.get("note") or "").startswith("closed by a reviewer without further action")
    if verdict["rule"] == "human_review" or not (noted or store.count("fixes", {"case_id": case["case_id"], "state": "rejected"})):
        return False
    said = {"subject": case["case_id"], "time": (">=", verdict["reviewed_at"] or "")}
    if store.count("activity_log", {**said, "action": "verdict.second_look"}):
        return False
    unclear = store.count("activity_log", {**said, "action": UNCLEAR})
    if not noted or unclear:
        return bool(unclear)
    from core.pipeline import current_fixes
    if any(f["state"] == "rejected" and not str(f["reason"] or "").startswith("withdrawn:") for f in current_fixes(store, case["case_id"])):
        activity(store, ACTOR, UNCLEAR, case["case_id"], {"verdict_id": verdict["verdict_id"], "why": "confirmed, or closed without action: both were recorded the same way after the fix was rejected"})
    else:
        store.update("verdicts", {"verdict_id": verdict["verdict_id"]}, {"review_outcome": DISMISSED})
    return True


def posted(store, case: dict, until: str | None = None) -> list[dict]:
    """What the agents posted for a case, up to a moment. A turn expires before the findings about it do, so once it is gone
    they may be incomplete, and a later investigation replaces them: the frozen copy in the labelled set then stands in,
    unless what is there is newer than the copy."""
    found = store.select("findings", {"case_id": case["case_id"]}, order="created_at asc")
    rows = [f for f in found if not until or (f["created_at"] or "") <= until]
    if len(rows) == len(found) and store.count("turns", {"turn_id": case["turn_id"]}):
        return rows
    kept = store.get("eval_set", case["case_id"])
    return kept["findings"] if kept and not any((f["created_at"] or "") > (kept["frozen_at"] or "") for f in rows) else rows


def _ruled(v: dict) -> list:
    """Which ruling this is. Evidence expires and a ruling does not: while this stays the same, nothing about the case is unlearned."""
    return [v["verdict_id"], v["reviewed_at"]]


def _checked_right(store, case: dict, v: dict) -> bool:
    """The figure was checked, it was right, and its source was in order. What was found when the ruling was first learned
    from holds for as long as the ruling does."""
    held = _get(store, "absorbed", case["case_id"], None)
    if held and held.get("ruled") == _ruled(v):
        return held["truth"] == NOBODY
    until = v["reviewed_at"] or util.iso()      # what a later investigation finds was not in front of the person
    claims = {f["claim"] for f in posted(store, case, until)}
    if not claims:
        latest = {m["sender"]: (m["payload"] or {}).get("claims") or [] for m in store.select("messages", {"case_id": case["case_id"], "kind": "report", "time": ("<=", until)}, order="time asc,seq asc")}
        claims = {c for said in latest.values() for c in said}
    return "answer_correct" in claims and not claims & {"answer_incorrect", "source_unhealthy"}


def truth_for(store, case: dict) -> tuple[str, str] | None:
    """The cause a person confirmed for a case as it stands: (hypothesis, how we know). None when nobody has, when they
    took it back, and when the case was opened again and has a newer verdict that nobody has read."""
    from core import approvals
    state, truth = ruling(store, case, approvals.current_verdict(store, case["case_id"]))
    return (truth, "reviewer") if state == "known" else None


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


def absorb(store, cfg, case_id: str) -> dict | None:
    """Learn from what a person last ruled on one case. Safe to call again: a case is counted once, counted anew when its
    ruling changes, and taken out when the ruling is taken back. Every call sets the counts right, so one that was
    interrupted is repaired by the next, or by the nightly sweep."""
    record = _learn(store, case_id)
    recount(store)
    _tell(store, {case_id: record} if record else {})
    return record


def _tell(store, learned: dict[str, dict]) -> None:
    n = sum(_get(store, "prior", "*", {}).values()) if learned else 0
    for case_id, record in learned.items():
        messages.post(store, case_id, ACTOR, "all", "learn", {"what": "overturned verdict" if record["lesson"] else "confirmed case", "scope": "all domains" if record["domain"] == "*" else record["domain"],
                                                              "truth": record["truth"], "n": n, "source": "reviewer"})


def _learn(store, case_id: str, afresh: bool = False) -> dict | None:
    """Write down what one case teaches: its `absorbed` row, in one statement. The counts follow from those rows (`recount`).
    Returns the row when it is new. `afresh` works out again what older code may have read differently."""
    case, last = store.get("cases", case_id), last_ruled(store, case_id)
    state, truth = ruling(store, case, last) if case else ("none", None)
    before = _get(store, "absorbed", case_id, None)
    if state != "none":
        from rules import precedents
        precedents.withdraw(store, case_id, *(reasoning.verdict_of(truth) if truth else (None, None)))
    if state != "known":
        if before and (state == "undetermined" or afresh):
            store.delete("memory", {"memory_id": f"absorbed:{case_id}"})
            activity(store, ACTOR, "memory.withdrawn", case_id, {"truth": before["truth"]})
        return None
    record = {"truth": truth, "domain": case["domain"] or "*", "ruled": _ruled(last)}
    if before and not afresh and {k: before.get(k) for k in record} == record:
        return None         # the same ruling: its evidence may have expired since, and what it taught has not
    record |= _evidence(store, case, last, None if afresh else before)
    record["lesson"] = _lesson(store, last, record["outcomes"], truth)
    row = _row("absorbed", case_id, record, 1.0)
    # One step: what was learned is never there without its entry, nor the entry twice. A rebuild says so once, not once per case.
    intents.run(store, "memory.absorb", case_id, None, [
        {"do": "update", "table": "memory", "where": {"memory_id": row["memory_id"]}, "values": {k: v for k, v in row.items() if k != "memory_id"}} if before else {"do": "insert", "table": "memory", "row": row}]
        + ([] if afresh else [intents.log(ACTOR, "memory.absorbed", case_id, {"truth": truth, "source": "reviewer"}, once=f"{last['verdict_id']} {truth} {record['ruled']}")]))
    return record


def _evidence(store, case: dict, last: dict, before: dict | None) -> dict:
    """What the person had before them: how each experiment came out, and which causes each agent committed itself to.
    An investigation after the case was opened again belongs to the next ruling."""
    findings, turn = posted(store, case, last["reviewed_at"]), store.get("turns", case["turn_id"])
    if turn is None and before and before.get("ruled") and not any((f.get("created_at") or "") > (before["ruled"][1] or "") for f in findings):
        return {k: before[k] for k in ("outcomes", "agents", "playbook")}       # nothing new was looked at, and the old evidence has begun to expire
    outcomes = reasoning.observe(findings, turn)        # a turn past retention settles nothing
    return {"outcomes": outcomes, "agents": [[f["agent"], round(f["confidence"], 2), implied(f)] for f in findings if implied(f)], "playbook": _decisive(store, case, outcomes)}


def _decisive(store, case: dict, outcomes: dict) -> list[str] | None:
    """[kind of case, the experiment that removed the most uncertainty]"""
    steps = store.select("beliefs", {"case_id": case["case_id"]}, order="step asc")
    drops = [(steps[i - 1]["entropy"] - s["entropy"], s["after"]) for i, s in enumerate(steps) if i and s["after"] in reasoning.EXPERIMENTS]
    return [f"{case['domain'] or '*'}|{case['trigger']}|{outcomes.get('status', 'ok')}", max(drops)[1]] if drops else None


def _lesson(store, ruled: dict, outcomes: dict, truth: str) -> list[str] | None:
    """[signature, rule, what it said] of the verdict a person replaced, when the truth turned out to be another."""
    case_id = ruled["case_id"]
    wrong = [v for v in store.select("verdicts", {"case_id": case_id}, order="created_at asc") if v["review_outcome"] == "overturned" and v["rule"] != "human_review"] if ruled["rule"] == "human_review" else []
    said = reasoning.said_by_rules(wrong[-1]["verdict"], wrong[-1]["sub_cause"]) if wrong else truth
    same = said == truth or wrong and wrong[-1]["verdict"] == ruled["verdict"] == "unresolved"
    return None if same else [signature(outcomes) or case_id, wrong[-1]["rule"], said]


def _counts(records: dict[str, dict]) -> dict[str, dict]:
    """Every count, worked out from what each case taught: {memory_id: row}."""
    prior, likelihood, lessons, books = defaultdict(Counter), defaultdict(lambda: defaultdict(Counter)), defaultdict(dict), {}
    agents: dict[str, dict] = {}
    for case_id, rec in sorted(records.items()):
        truth = rec["truth"]
        for scope in {rec["domain"], "*"}:
            prior[scope][truth] += 1
        for variable, outcome in rec["outcomes"].items():
            likelihood[variable][outcome][truth] += 1
        for agent, conf, means in rec["agents"]:
            hit, cal = int(truth in means), agents.setdefault(agent, {"n": 0, "hits": 0, "brier": 0.0, "bins": {}})
            b = cal["bins"].setdefault(f"{min(0.9, int(conf * 10) / 10):.1f}", [0, 0])
            b[0], b[1], cal["n"], cal["hits"] = b[0] + hit, b[1] + 1, cal["n"] + 1, cal["hits"] + hit
            cal["brier"] = round(cal["brier"] + (conf - hit) ** 2, 6)
        if rec.get("playbook"):
            key, agent = rec["playbook"]
            book = books.setdefault(key, {"n": 0, "decisive": Counter(), "truth": Counter()})
            book["n"] += 1
            book["decisive"][agent] += 1
            book["truth"][truth] += 1
        if rec.get("lesson"):
            sig, rule, said = rec["lesson"]
            lessons[sig][case_id] = [rule, said, truth]
    rows = [_row("prior", s, dict(c), sum(c.values())) for s, c in prior.items()]
    rows += [_row("likelihood", v, {o: dict(c) for o, c in t.items()}, sum(sum(c.values()) for c in t.values())) for v, t in likelihood.items()]
    rows += [_row("calibration", a, cal, cal["n"]) for a, cal in agents.items()]
    rows += [_row("playbook", k, {"n": b["n"], "decisive": dict(b["decisive"]), "truth": dict(b["truth"])}, b["n"]) for k, b in books.items()]
    for sig, by_case in lessons.items():
        votes = Counter(tuple(v) for v in by_case.values())
        rule, said, truth = max(votes, key=lambda v: (votes[v], v))
        rows.append(_row("lesson", sig, {"rule": rule, "said": said, "truth": truth, "cases": sorted(by_case)[:20], "by_case": by_case}, len(by_case)))
    return {r["memory_id"]: r for r in rows}


def recount(store) -> int:
    """Make the counts say what the `absorbed` rows say. Nothing is added to an old count, so running it again after a stop,
    or twice at once, does no harm. Returns how many counts were not right."""
    _records.held = None
    held = store.select("memory", {"kind": ("in", ["absorbed", *COUNTS])})
    want = _counts({m["scope"]: m["value"] for m in held if m["kind"] == "absorbed"})
    have = {m["memory_id"]: m for m in held if m["kind"] != "absorbed"}
    wrong = [r for i, r in want.items() if i in have and (have[i]["value"], have[i]["weight"]) != (r["value"], r["weight"])]
    for r in wrong:
        store.update("memory", {"memory_id": r["memory_id"]}, {k: r[k] for k in ("value", "weight", "updated_at")})
    new, gone = [r for i, r in want.items() if i not in have], sorted(set(have) - set(want))
    store.insert_absent("memory", new)
    if gone:
        store.delete("memory", {"memory_id": ("in", gone)})
    return len(wrong) + len(new) + len(gone)


def sweep(store, cfg) -> dict:
    """Learn from every ruling not yet learned from, then look for proposals. Run after reviews and nightly."""
    upgrade(store, cfg)
    done = {case["case_id"]: record for case in store.select("cases", columns=["case_id"]) if (record := _learn(store, case["case_id"]))}
    recount(store)
    _tell(store, done)
    return {"absorbed": len(done), "proposals": propose(store, cfg), "memory": store.count("memory")}


def upgrade(store, cfg) -> int | None:
    """Rebuild memory when it was counted by older code. Older counts hold causes that were counted twice, so they are
    never carried over: the stored cases are counted again. None when memory is already current. Safe to run again after a stop."""
    if (setting(store, "memory.version", None) or 0) >= MEMORY_VERSION:
        return None
    n = rebuild(store, cfg) if store.count("memory", {"kind": "absorbed"}) else 0
    set_setting(store, "memory.version", MEMORY_VERSION, ACTOR)
    return n


def rebuild(store, cfg) -> int:
    """Learn again from the cases themselves. A case whose turn is past retention still counts its truth, and its evidence
    where the labelled set holds a copy; the experiments nobody holds any more are not counted. Returns how many cases were learned from."""
    cases = {c["case_id"] for c in store.select("cases", columns=["case_id"])}
    n = sum(1 for case_id in sorted(cases) if _learn(store, case_id, afresh=True))
    if lost := [m["memory_id"] for m in store.select("memory", {"kind": "absorbed"}, columns=["memory_id", "scope"]) if m["scope"] not in cases]:
        store.delete("memory", {"memory_id": ("in", lost)})
    recount(store)
    activity(store, ACTOR, "memory.rebuilt", "memory", {"cases": n, "version": MEMORY_VERSION})
    return n


def ceiling(store, agent: str, minimum: int = 8) -> float | None:
    """The confidence an agent has earned: its hit rate so far, with a small allowance. None until there is a record."""
    cal = _record(store, agent)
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
    """Look for a change the record supports. Each proposal carries its replay on past cases.

    A wrong verdict counts against the threshold only when it skipped review. One that a person was always going to
    read is not an escape, whatever its confidence was."""
    made = 0
    issued = [v for v in store.select("verdicts") if v["rule"] not in NOT_BY_RULES]
    looked = [v for v in issued if v["skipped_review"] and v["review_outcome"] in ("confirmed", "overturned")]
    closed = privacy.Gate(store, {}, cfg.setting("privacy.min_group_size")).closed_cases()
    left = lambda rows: [v for v in rows if v["case_id"] not in closed]     # noqa: E731
    change = _threshold_change(store, cfg, issued, looked)
    if change:
        found, seen = change
        made += _propose(store, "threshold", "review_confidence", found, *seen(issued, looked), openly=seen(left(issued), left(looked)) if closed else None)
    by_rule = defaultdict(lambda: [0, 0])
    for v in looked:
        by_rule[v["rule"]][0] += 1
        by_rule[v["rule"]][1] += v["review_outcome"] == "overturned"
    standing = setting(store, "rules.always_review", []) or []
    for rule, (n, bad) in by_rule.items():
        if n >= 4 and bad >= 2 and bad / n >= cfg.threshold("overturn_alarm", 0.2) and rule not in standing:
            made += _propose(store, "rule_review", rule, {"always_review": True}, *_under_review(rule, issued, looked), openly=_under_review(rule, left(issued), left(looked)) if closed else None)
    return made


def _under_review(rule: str, issued: list[dict], looked: list[dict]) -> tuple[dict, dict]:
    """(evidence, replay) for reading every verdict of one rule."""
    read = [v["review_outcome"] == "overturned" for v in looked if v["rule"] == rule]
    return {"reviewed": len(read), "overturned": sum(read)}, \
        {"cases": len(read), "extra_reviews": sum(1 for v in issued if v["rule"] == rule and v["skipped_review"]), "overturns_caught": sum(read), "overturns_seen": sum(read)}


def _threshold_change(store, cfg, issued: list[dict], looked: list[dict]) -> tuple | None:
    """The change of the review threshold, and a function that gives (evidence, replay) for it over any of the verdicts. None for no change.

    Raising it takes two escapes: the new value is the lowest that would leave an estimated error rate within the target.
    Lowering it takes proof: at each step down, the verdicts that would skip review must be shown (95% sure) to be wrong
    no more often than the target. The steps are taken in order and stop at the first that fails, so trying several does
    not raise the chance of a mistake. Those verdicts are the randomly sampled ones and the ones people had to read
    only because their confidence was low."""
    now, target = cfg.threshold("review_confidence", 0.7), cfg.threshold("escape_target", ESCAPE_TARGET)
    drawn = {s["verdict_id"]: s["probability"] for s in store.select("audit_samples", columns=["verdict_id", "probability"])}
    weighed = lambda looked: [(v["confidence"], v["review_outcome"] == "overturned", 1 / drawn[v["verdict_id"]]) for v in looked if drawn.get(v["verdict_id"])] or [(v["confidence"], v["review_outcome"] == "overturned", 1.0) for v in looked]  # noqa: E731
    slipped = lambda looked: [v for v in looked if v["review_outcome"] == "overturned" and now <= v["confidence"] < 0.95]  # noqa: E731
    replay = lambda to, issued, looked: {"cases": len(issued), "extra_reviews": (1 if to > now else -1) * sum(1 for v in issued if min(now, to) <= v["confidence"] < max(now, to) and bool(v["skipped_review"]) == (to > now)),  # noqa: E731
                                         "overturns_caught": sum(1 for v in slipped(looked) if v["confidence"] < to), "overturns_seen": len(slipped(looked)), "target": target}
    known, escaped = weighed(looked), slipped(looked)
    if len(escaped) >= 2:
        steps = sorted({round(min(0.95, v["confidence"] + 0.01), 2) for v in escaped})
        to = next((t for t in steps if weighted_rate([(bad, w) for c, bad, w in known if c >= t])["rate"] <= target), steps[-1])
        return ({"from": now, "to": to}, lambda issued, looked: ({"escaped_overturns": [v["case_id"] for v in slipped(looked)][:10], "looked_at": len(looked)}, replay(to, issued, looked))) if to > now else None
    if not drawn:
        return None
    from rules import engine
    always = engine.active_rules(store).get("always_review") or []
    read = lambda issued: [v for v in issued if v["skipped_review"] is False and not v["review_reasons"] and v["verdict"] not in always and v["review_outcome"] in ("confirmed", "overturned")]  # noqa: E731
    rate = lambda t, issued, looked: weighted_rate([(bad, w) for _, bad, w in weighed(looked)] + [(v["review_outcome"] == "overturned", 1.0) for v in read(issued) if t <= v["confidence"] < now])  # noqa: E731
    spare, to, shown = read(issued), now, None
    for t in [round(now - 0.05 * k, 2) for k in range(1, 10) if now - 0.05 * k >= 0.5]:
        e = rate(t, issued, looked)
        if e["upper"] > target:
            break
        if any(t <= v["confidence"] < to for v in spare):        # a step nothing was seen on is no evidence for taking it
            to, shown = t, e
    return ({"from": now, "to": to}, lambda issued, looked: ({"shown": rate(to, issued, looked), "target": target}, replay(to, issued, looked))) if shown else None


def weighted_rate(rows: list[tuple[bool, float]]) -> dict:
    """The share of wrong ones among all, from a sample where each stands for `weight` others, with 95% one-sided bounds.

    Uneven weights carry less information than their number suggests, so the bounds use the number of equal ones they are worth."""
    total = sum(w for _, w in rows)
    if not total:
        return {"n": 0, "wrong": 0, "rate": 0.0, "lower": 0.0, "upper": 1.0}
    rate, worth = sum(w for bad, w in rows if bad) / total, total ** 2 / sum(w * w for _, w in rows)
    return {"n": len(rows), "wrong": sum(1 for bad, _ in rows if bad), "rate": round(rate, 4), "lower": round(stats.lower(rate * worth, worth), 4), "upper": round(stats.upper(rate * worth, worth), 4)}


# ---- another set of rules --------------------------------------------------------------------------
def propose_rule_set(store, cfg, rules: dict, by: str = ACTOR, sub_causes: list[str] | None = None, back: bool = False) -> int:
    """Put another version of the verdict rules before an admin, with how it decides every labelled case. The proposal
    holds the rules themselves: what is approved is what will run, whatever happens to the file later. With a new rule set
    come the sub-causes its verdicts may carry: all the proposed ones, unless named."""
    from board.schema import PROPOSED_SUB_CAUSES
    from core import evals
    from rules import engine
    now, causes = engine.active_rules(store), list(PROPOSED_SUB_CAUSES if sub_causes is None else sub_causes)
    if rules.get("version") == now.get("version"):
        raise ValueError("this rule set is already the one in use")
    evals.freeze(store, cfg)
    score = lambda store: evals.run(store, cfg, f"Scoring rule set {rules.get('version')}", "what_if", rules=rules, sub_causes=causes, by=by, save=False)  # noqa: E731
    m, seen = score(store), privacy.Gate(store, {}, cfg.setting("privacy.min_group_size")).view()
    openly = None if seen is store else score(seen)
    if openly:          # what was decided is one thing for everybody. The reasons may count cases that not everybody may see
        openly |= {"passed": m["passed"], "reasons": openly["reasons"] if openly["passed"] == m["passed"] else [evals.LEFT_OUT]}
    return _propose(store, "rule_set", str(rules.get("version")), {"from": now.get("version"), "to": rules.get("version"), "rules": rules, "sub_causes": causes, "back": back},
                    *_scored(rules, m), by, openly and _scored(rules, openly))


def _scored(rules: dict, m: dict) -> tuple[dict, dict]:
    """(evidence, replay) for another rule set, from its run on the labelled cases."""
    keep, changes = ("n", "accuracy", "cause_accuracy", "escaped", "escaped_upper", "review_rate"), m.get("changes") or []
    return {"version": rules.get("version"), "now": {k: (m["baseline"] or {}).get(k) for k in keep}, "then": {k: m["metrics"].get(k) for k in keep}, "passed": m["passed"], "reasons": m["reasons"]}, \
        {"cases": m["metrics"]["n"], "extra_reviews": sum(c["review"] - c["review_now"] for c in changes), "overturns_caught": sum(c["escapes_now"] and not c["escapes"] for c in changes),
         "overturns_seen": sum(c["escapes_now"] for c in changes), "changes": changes[:200]}


def propose_rollback(store, cfg, by: str = ACTOR) -> int:
    """The way back to the rules in use before the last change, by the same path: scored, shown to an admin, logged."""
    from rules import engine
    previous = (setting(store, "rules.active", None) or {}).get("previous") or {"rules": engine.load_rules(), "sub_causes": []}
    return propose_rule_set(store, cfg, previous["rules"], by, previous["sub_causes"], back=True)


def _activate(store, change: dict, by: str) -> None:
    """Make an approved rule set the one that decides. The engine is asked afterwards: a build that cannot run another
    rule set must not say that it does."""
    from rules import engine
    before, causes = setting(store, "rules.active", None), setting(store, "rules.sub_causes", None)
    set_setting(store, "rules.active", {"version": change["to"], "rules": change["rules"], "previous": {"rules": engine.active_rules(store), "sub_causes": causes or []}, "approved_by": by, "at": util.iso()}, by)
    set_setting(store, "rules.sub_causes", change["sub_causes"], by)
    if engine.active_rules(store).get("version") != change["to"]:
        for key, value in (("rules.active", before), ("rules.sub_causes", causes)):
            set_setting(store, key, value, by)
        raise ValueError("this version of Arbiter cannot switch rule sets yet: nothing was changed")


def _propose(store, kind: str, target: str, change: dict, evidence: dict, replay: dict, by: str = ACTOR, openly: tuple[dict, dict] | None = None) -> int:
    """Put a change before an admin. `openly`: the same evidence and replay without the cases that not everybody may see, where
    there are some. Whoever may not see them reads that (core/privacy.py View). Returns 0 when it is waiting already. What the nightly search found is not brought back
    after a decision on it. A rule set is asked for by a person, who may ask again: the way back must stay open."""
    asked = kind == "rule_set"
    for p in store.select("proposals", {"kind": kind, "target": target}):
        if p["state"] == "proposed" and (not asked or p["change"] == change) or (not asked and p["change"] == change and p["state"] in ("approved", "rejected")):
            return 0
    pid = util.new_id("prop")
    if openly:
        evidence = {**evidence, "openly": {"evidence": openly[0], "replay": openly[1]}}
    store.insert("proposals", {"proposal_id": pid, "kind": kind, "target": target, "change": change, "evidence": evidence, "replay": replay, "state": "proposed",
                               "proposed_by": by, "decided_by": None, "reason": None, "created_at": util.iso(), "decided_at": None})
    messages.post(store, None, ACTOR, "admin", "learn", {"what": "proposal", "scope": target, "n": (openly[1] if openly else replay).get("cases", 0)})
    activity(store, by, "proposal.made", pid, {"kind": kind, "target": target, "change": {k: v for k, v in change.items() if k != "rules"}})
    return 1


def decide_proposal(store, cfg, proposal_id: str, by: str, approve: bool, reason: str) -> dict:
    p = store.get("proposals", proposal_id)
    if not p or p["state"] != "proposed":
        raise ValueError("this proposal is not waiting for a decision")
    if len((reason or "").strip()) < 10:
        raise ValueError("a written reason of at least 10 characters is required")
    from rules import precedents
    if approve:
        from core import evals              # no change to how verdicts are reached ships without a scorecard
        evals.freeze(store, cfg)
        change, kind = p["change"], p["kind"]
        held = list(setting(store, "rules.always_review", []) or [])
        candidate = evals.run(store, cfg, f"Proposal: {kind} {p['target']}", proposal_id,
                              threshold=change["to"] if kind == "threshold" and p["target"] == "review_confidence" else None,
                              review_rules=sorted(set(held) | {p["target"]}) if kind == "rule_review" else None,
                              rules=change["rules"] if kind == "rule_set" else None, sub_causes=change["sub_causes"] if kind == "rule_set" else None,
                              ruling=store.get("precedents", change["precedent_id"]) if kind == "metric_ruling" else None, by=by)
        # Going back to rules that decided before is scored and shown like any change, and never refused: it is the way out.
        if not candidate["passed"] and not (kind == "rule_set" and change.get("back")):
            raise ValueError("this change fails the evaluation and cannot be approved: " + "; ".join(candidate["reasons"]))
        if kind == "threshold":
            store.update_setting("thresholds", lambda over: {**(over or {}), p["target"]: change["to"]}, by)
            activity(store, by, "setting.changed", "thresholds", {"value": {p["target"]: change["to"]}})
        elif kind == "rule_review":
            set_setting(store, "rules.always_review", sorted(set(held) | {p["target"]}), by)
        elif kind == "rule_set":
            _activate(store, change, by)
        elif kind == "metric_ruling":
            precedents.put_in_force(store, change["precedent_id"], by)
    elif p["kind"] == "metric_ruling":
        precedents.refuse(store, p["change"]["precedent_id"], by)
    store.update("proposals", {"proposal_id": proposal_id}, {"state": "approved" if approve else "rejected", "decided_by": by, "reason": reason.strip(), "decided_at": util.iso()})
    activity(store, by, "proposal.approved" if approve else "proposal.rejected", proposal_id, {"kind": p["kind"], "target": p["target"], "reason": reason.strip()})
    return store.get("proposals", proposal_id)
