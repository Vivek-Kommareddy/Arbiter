"""FRIDAY — the supervisor.

FRIDAY runs every investigation and holds every agent to its charter. It posts
no findings and issues no verdicts: it decides what to run next, keeps a belief
over the candidate causes, argues against its own leading explanation, and
stops any agent that steps out of line.

For one case FRIDAY does this, and every step lands on the agent board:

1. **Plan.** Start from a prior learned from confirmed cases in the same
   domain. Order the experiments by expected information gain per unit of cost,
   unless a playbook from earlier cases says which experiment settles this kind.
2. **Dispatch and listen.** Send one agent at a time. Check what comes back
   against the charter (guardrails below), then update the belief.
3. **Dig deeper when it is worth it.** If the cause is still open after the
   standard experiments, send the Analyst, which may call a hosted model and
   the Genie Code task. If the cause is settled, skip it and say so. No agent
   that costs money runs when nothing it could find would change the verdict,
   the need for a person or the fix (`worth.py`).
4. **Cross-examine.** An agent whose finding sits badly with a colleague's
   objects, and the colleague answers from the board (`crossexam.py`). Points
   nothing settles are listed as gaps in the case file.
5. **Challenge.** Take the two strongest alternatives to the leading
   explanation and ask what on the board rules each one out. An alternative
   nothing rules out sends the case to a person, and so does an explanation the
   Sceptic broke.
6. **Look for what the rules leave out.** A second cause, a cause that was only
   guessed at, two checks that disagree: each sends the case to a person, with
   the reason (`holds.py`).
7. **Compare with the rules.** The fixed rules decide the verdict. If FRIDAY's
   belief strongly favours a different cause, a person decides.
8. **Ask how far it reaches, last.** Once a fault in the answer is settled, by
   the rules or by a person, the Hunter maps it (`map_reach`).

Guardrails, checked on every agent run:

* a finding type outside the agent's charter is removed (strike)
* spending over the charter's cap for one case (strike)
* evidence that points at nothing (strike)
* confidence above what the agent's record has earned is capped
* two agents contradicting each other holds the case for a person
* model output that fails screening is discarded (strike against the caller)
* an agent that crashes is caught (strike)

Three strikes suspend an agent: FRIDAY stops dispatching it, every case that
needed it goes to a person, and only an admin can reinstate it, with a reason.
"""
from __future__ import annotations

from core.platform import TRANSIENT, LostLease
from core.store import WriteConflict

import threading
from collections import Counter, defaultdict
from pathlib import Path

import yaml

from agents.analyst.agent import Analyst
from agents.access_steward.agent import AccessSteward
from agents.base import Ctx
from agents.context_keeper.agent import ContextKeeper
from agents.diagnoser.agent import Diagnoser
from agents.forensic.agent import Forensic
from agents.hunter.agent import Hunter
from agents.lineage.agent import Lineage
from agents.reader.agent import Reader
from agents.reconciler.agent import Reconciler
from agents.repairer.agent import Repairer
from agents.sceptic.agent import Sceptic
from agents.tracer.agent import Tracer
from agents.verifier.agent import Verifier
from agents.friday import crossexam, holds, worth
from board import messages
from board.schema import HOLD_REASONS, TABLES, active_sub_causes
from core import approvals, controls, learning, llm, reasoning, util
from core.log import activity
from rules import engine, precedents

NAME, VERSION = "friday", "1"
CHARTERS = yaml.safe_load((Path(__file__).resolve().parents[2] / "config" / "charters.yaml").read_text())
ROSTER = {a.name: a for a in (ContextKeeper(), AccessSteward(), Reader(), Forensic(), Tracer(), Verifier(), Lineage(), Reconciler(), Diagnoser(),
                               Repairer(), Sceptic(), Analyst(), Hunter())}
AFTER_VERDICT = ("hunter",)          # how far a fault reaches is no evidence about what it is: mapped once the fault is settled (`map_reach`)
SETTLED_SKIPS = ("context_keeper", "access_steward", "verifier", "lineage", "reconciler", "diagnoser", "repairer", "sceptic", "analyst")      # immune memory: a settled pattern is not re-investigated
CONTRADICTIONS = [("answer_correct", "answer_incorrect"), ("source_healthy", "source_unhealthy"), ("stated_expectation", "no_expectation")]
BRIEF_SCHEMA = {"summary": "text:600", "risk": "enum:low|medium|high"}
PROMPT = Path(__file__).with_name("prompt.md")
_local = threading.local()


def charter(agent: str) -> dict:
    return CHARTERS["agents"].get(agent, {"claims": [], "max_cost": 0.0})


# ---- agent health ----------------------------------------------------------------------------
def _blank(agent: str) -> dict:
    return {"agent": agent, "state": "active", "strikes": 0, "runs": 0, "violations": 0, "reason": None, "calibration": {}, "updated_at": None}


def healths(store, agents=None) -> dict[str, dict]:
    """{agent: its state, strikes, violations and the cases it worked}. Only the state is stored, and only a suspension or an admin
    writes it. The rest is counted from what happened, one row an event: two workers that add to a stored number at the same time lose one.
    `strikes` in the row is where the count stood at `updated_at`, which a reinstatement sets; a strike after that adds to it."""
    only = {} if agents is None else {"agent": ("in", sorted(agents))}
    rows = {r["agent"]: r for r in store.select("agent_health", only)}
    strikes, events, runs = defaultdict(list), Counter(), Counter()
    for g in store.select("guard_events", only, columns=["agent", "severity", "time"]):
        events[g["agent"]] += 1
        if g["severity"] == "strike":
            strikes[g["agent"]].append(g["time"])
    for r in store.group("messages", ["sender", "kind"], where={"kind": ("in", ["report", "handoff"]), **({"sender": only["agent"]} if only else {})}):      # a report is a case an agent worked. FRIDAY ends each with a handoff
        runs[r["sender"]] += r["n"]
    out = {}
    for a in {*rows, *events, *runs, *(agents or ())} if agents is None else set(agents):
        row = rows.get(a) or _blank(a)
        since = [t for t in strikes[a] if not row["updated_at"] or util.parse_ts(t) > util.parse_ts(row["updated_at"])]
        out[a] = {**row, "strikes": (row["strikes"] or 0) + len(since), "violations": max(row["violations"] or 0, events[a]), "runs": runs[a]}
    return out


def health(store, agent: str) -> dict:
    return healths(store, [agent])[agent]


def _put(store, agent: str, seen: dict, **values) -> bool:
    """Write the state of an agent. Returns whether it was written. With `seen`, only where nobody changed it since it was read."""
    row = store.get("agent_health", agent)
    if row is None:
        store.upsert("agent_health", {**_blank(agent), **values})
        return True
    n = store.update("agent_health", {"agent": agent, **{k: seen[k] for k in ("state", "updated_at") if k in seen}}, values)
    return n != 0 if n is not None else (store.get("agent_health", agent) or {}).get("reason") == values["reason"]


def strike(store, case_id: str | None, agent: str, rule: str, action: str, detail: dict | None = None, severity: str = "strike") -> None:
    """Record a guardrail event. A strike counts toward suspension; a note does not."""
    store.insert("guard_events", {"event_id": util.new_id("grd"), "time": util.iso(), "case_id": case_id, "agent": agent, "rule": rule,
                                  "severity": severity, "action": action, "detail": detail or {}})
    if severity == "strike":
        row = health(store, agent)
        if row["strikes"] >= int(CHARTERS.get("strikes_to_suspend", 3)) and row["state"] == "active" and \
                _put(store, agent, {k: row[k] for k in ("state", "updated_at")}, state="suspended", reason=rule):      # what an admin decided in the meantime stands
            action = "suspended"
            approvals.alert(store, "agent_suspended", f"FRIDAY suspended the {agent} agent after repeated charter violations ({rule.replace('_', ' ')}). Cases that need it go to a person.", case_id)
    messages.post(store, case_id, NAME, agent, "guard", {"agent": agent, "rule": rule, "action": action, "severity": severity})
    activity(store, NAME, "guard." + rule, case_id or agent, {"agent": agent, "action": action, **(detail or {})})


def reinstate(store, agent: str, by: str, reason: str) -> dict:
    if agent not in ROSTER:
        raise ValueError("unknown agent")
    if len((reason or "").strip()) < 10:
        raise ValueError("a written reason of at least 10 characters is required")
    _put(store, agent, {}, state="active", strikes=0, reason=None, updated_at=util.iso())
    activity(store, by, "agent.reinstated", agent, {"reason": reason.strip()})
    return health(store, agent)


def suspend(store, agent: str, by: str, reason: str) -> dict:
    if agent not in ROSTER:
        raise ValueError("unknown agent")
    if len((reason or "").strip()) < 10:
        raise ValueError("a written reason of at least 10 characters is required")
    _put(store, agent, {}, state="suspended", reason="suspended_by_admin")
    activity(store, by, "agent.suspended", agent, {"reason": reason.strip()})
    return health(store, agent)


# ---- guardrails -------------------------------------------------------------------------------
def inspect(store, case_id: str, agent: str, rows: list[dict], there: dict | None = None) -> list[dict]:
    """Hold one agent's findings to its charter. Returns the findings that may stay on the board. `there` remembers, for
    one case, which rows evidence may point at."""
    ch, kept, there = charter(agent), [], {} if there is None else there

    def exists(table, key) -> bool:      # nearly every finding points at the same turn: look once
        if (table, key) not in there:
            there[table, key] = store.get(table, key) is not None
        return there[table, key]
    for r in rows:
        if r["claim"] not in ch["claims"]:
            store.delete("findings", {"finding_id": r["finding_id"]})
            strike(store, case_id, agent, "out_of_charter_claim", "finding_removed", {"claim": r["claim"]})
            continue
        bad = [e for e in (r["evidence"] or []) if e.get("table") not in TABLES or (e.get("id") and e["table"] in ("turns", "cases") and not exists(e["table"], e["id"]))]
        if bad:
            store.delete("findings", {"finding_id": r["finding_id"]})
            strike(store, case_id, agent, "evidence_points_nowhere", "finding_removed", {"claim": r["claim"]})
            continue
        cap = learning.ceiling(store, agent)
        if cap is not None and r["confidence"] > cap + 1e-9 and r["claim"] != "skipped":
            store.update("findings", {"finding_id": r["finding_id"]}, {"confidence": round(cap, 3)})
            strike(store, case_id, agent, "confidence_above_record", "confidence_capped", {"claim": r["claim"], "from": r["confidence"], "to": round(cap, 3)}, severity="note")
            r = {**r, "confidence": round(cap, 3)}
        kept.append(r)
    spent = sum(r["cost"] or 0 for r in kept)
    if spent > ch["max_cost"] + 1e-9:
        strike(store, case_id, agent, "over_budget", "flagged", {"spent": round(spent, 3), "cap": ch["max_cost"]})
    return kept


def contradictions(findings: list[dict]) -> list[tuple[str, str]]:
    claims = {f["claim"] for f in findings}
    return [(a, b) for a, b in CONTRADICTIONS if a in claims and b in claims]


# ---- the investigation ------------------------------------------------------------------------
def supervise(store, cfg, platform, case: dict) -> dict:
    """Run one case's investigation. Returns {settled, known, steps, cost, hold}."""
    for table in ("messages", "beliefs"):          # an investigation that runs again starts a clean thread
        store.delete(table, {"case_id": case["case_id"]})
    snapshots: list[dict] = []
    _local.snapshots = snapshots
    try:
        with messages.buffered(store, case["case_id"]):
            out = _supervise(store, cfg, platform, case)
        store.insert("beliefs", snapshots)          # the whole belief trail in one write
        return out
    except LostLease:
        raise                                       # another worker owns the case and its thread: write nothing
    except BaseException:
        store.insert("beliefs", snapshots)          # a failed investigation still shows how far it got
        raise
    finally:
        _local.snapshots = None


def _supervise(store, cfg, platform, case: dict) -> dict:
    case_id, ctx = case["case_id"], Ctx(store, cfg, platform, case)
    turn = store.get("turns", case["turn_id"]) or {}
    rules, approved, threshold = engine.active_rules(store), active_sub_causes(store), cfg.threshold("review_confidence", 0.7)      # one reading for the whole case
    from core.pipeline import covering_case
    known = None if case["planted"] else covering_case(store, case)
    # A ruling on a definition settles nothing here: whether this case is that dispute at all is what the investigation has to show.
    settled = "known_pattern" if known else None
    if not settled:      # a case investigated again starts from an empty board: old findings are not evidence about the new failure
        store.delete("findings", {"case_id": case_id})
    ruled = precedents.for_case(store, case)

    belief = reasoning.Belief(learning.load(store), case.get("domain"))
    # The same belief without what confirmed cases taught. What was learned may send a case to a person, and may not keep one from a person
    # where the belief Arbiter was built with would have sent it: a confirmation is one click, and no admin approved what follows from it.
    plain, taught = reasoning.Belief(), any(belief.learned.values())
    for b in (belief, plain):
        b.update(reasoning.observe([], turn))
    step, hold, total_cost = 0, [], 0.0
    _snapshot(store, case_id, step, "prior", belief)

    remaining = [a for a in ROSTER if a not in AFTER_VERDICT and not (settled and a in SETTLED_SKIPS)]
    idle = [a for a in remaining if not ROSTER[a].built]
    remaining = [a for a in remaining if a not in idle]
    # An agent that is not built yet is on record as such and stays off the board: no step, no message, no belief.
    store.insert("findings", [row for a in idle for row in ROSTER[a].rows(ctx, ROSTER[a].run(ctx))])
    favourite = None if settled else learning.playbook(store, case, belief.seen.get("status", "ok"))
    order = _order(belief, remaining, favourite)
    top, p = belief.ranked()[0]
    messages.post(store, case_id, NAME, "all", "plan", {"steps": order, "reason": settled or ("playbook" if favourite else "information_gain"), "top": top, "p": round(p, 3),
                                                         "budget": float(cfg.get("budget.case_cost_cap", 8.0))})
    board = ctx.findings()      # read again after each agent that ran, and only then
    worthless = lambda a, beliefs=(belief, plain) if taught else (belief,): not settled and reasoning.EXPERIMENTS[a]["cost"] > 0 and a != "verifier" and not worth.could_matter(  # noqa: E731
        a, board, rules, ruled, threshold, hold, ctx.failed_turn(), approved,
        lambda found, v: any(_doubted(cfg, b.with_more(reasoning.observe(found, turn)), v, _broken(found)) for b in beliefs), **_about(ctx))
    suspended = {h["agent"] for h in store.select("agent_health") if h["state"] != "active"}      # as the case begins: an agent runs once in it
    ran: set[str] = set(idle)
    extra: set[str] = set()      # sent only because of what was learned. What they find is no news to the belief without it
    there: dict = {}
    ran_ok: list[str] = []
    while remaining and step < 2 * len(ROSTER):
        ready = [a for a in remaining if all(d in ran or d not in ROSTER or (settled and d in SETTLED_SKIPS) for d in reasoning.EXPERIMENTS[a]["after"])]
        if not ready:
            break
        # What cannot matter on this board may matter on the next one: an agent is left out only when no other is left to run first.
        queue = _order(belief, ready, favourite)
        agent = next((a for a in queue if not worthless(a)), None)
        useless, agent = agent is None, agent or queue[0]
        remaining.remove(agent)
        ran.add(agent)
        gain, est = belief.gain(agent), reasoning.EXPERIMENTS[agent]["cost"]
        skip = "agent_suspended" if agent in suspended else _skip_reason(store, cfg, ctx, belief, agent, total_cost, est)
        if taught and skip == "cause_already_settled":
            skip = _skip_reason(store, cfg, ctx, plain, agent, total_cost, est)
        if useless and not skip:
            skip = "cannot_change_the_outcome"
        if skip:
            messages.post(store, case_id, NAME, agent, "skip", {"agent": agent, "reason": skip, "gain": gain})
            if skip == "agent_suspended":
                hold.append("agent_suspended")
            continue
        if taught and (_skip_reason(store, cfg, ctx, plain, agent, total_cost, est) or worthless(agent, (plain,))):
            extra.add(agent)
        step += 1
        sent = messages.post(store, case_id, NAME, agent, "dispatch", {"gain": gain, "cost": est, "step": step})
        before = belief.entropy()
        try:
            rows = ROSTER[agent].execute(ctx)
        except TRANSIENT:
            # The platform did not answer. That says nothing about the agent or the case: no strike, no verdict
            # on partial evidence. The whole attempt is retried later by the queue, with a growing wait.
            raise
        except LostLease:                             # not ours any more: stop at once, and never call it the agent's fault
            raise
        except WriteConflict:
            raise
        except Exception as exc:                      # an agent that falls over must not take the case with it
            store.delete("findings", {"case_id": case_id, "agent": agent})
            strike(store, case_id, agent, "crashed", "run_discarded", {"error": type(exc).__name__})
            hold.append("agent_crashed")
            continue
        if agent == "analyst" and ROSTER[agent].last_call.get("status") in ("injection", "off_schema", "unparsed"):
            strike(store, case_id, agent, "model_output_" + ROSTER[agent].last_call["status"], "output_discarded", {"model": ROSTER[agent].last_call.get("model")})
        rows = inspect(store, case_id, agent, rows, there)
        ran_ok.append(agent)
        cost = sum(r["cost"] or 0 for r in rows)
        total_cost += cost
        messages.post(store, case_id, agent, NAME, "report", {"claims": [r["claim"] for r in rows], "detail": _detail(rows)},
                      confidence=max([r["confidence"] for r in rows], default=None), cost=cost, reply_to=sent)
        board = ctx.findings()
        belief.update(reasoning.observe(board, turn))
        plain.update(reasoning.observe([f for f in board if f["agent"] not in extra] if extra else board, turn))
        _snapshot(store, case_id, step, agent, belief)
        (top, p), (second, p2) = belief.ranked()[:2]
        messages.post(store, case_id, NAME, "all", "belief", {"top": top, "p": round(p, 3), "runner_up": second, "p2": round(p2, 3),
                                                              "entropy": round(belief.entropy(), 3), "moved": round(belief.entropy() - before, 3)})
    findings = board
    for a, b in contradictions(findings):
        strike(store, case_id, NAME, "contradiction", "held_for_a_person", {"between": [a, b]}, severity="note")
        hold.append("contradiction")

    crossexam.post(store, case_id, findings)
    if not settled:
        told = {a for a in ran_ok if any(v in belief.seen for v in reasoning.EXPERIMENTS[a]["variables"])}
        open_one = plain if _still_open(plain, _broken(findings)) and not _still_open(belief, _broken(findings)) else belief
        hold += _challenge(store, case_id, open_one, [a for a in ROSTER if ROSTER[a].built and a not in told and a not in AFTER_VERDICT], _broken(findings))
    decided = engine.decide(findings, rules, precedents=precedents.for_case(store, case), review_threshold=threshold)
    if not settled:      # a shipped fix that covers this case was made by people who saw its evidence
        hold += holds.reasons(findings, decided, approved, **_about(ctx))
    hold += _compare(store, cfg, case, belief, findings, settled, decided, plain)
    own = _brief(store, cfg, platform, case_id, belief, findings, hold)
    hold = list(dict.fromkeys(hold))
    if set(hold) - set(HOLD_REASONS):
        raise ValueError(f"unknown hold reason {sorted(set(hold) - set(HOLD_REASONS))[0]!r}")
    messages.post(store, case_id, NAME, "rules", "handoff", {"steps": step, "cost": round(total_cost, 3), "next": "a person reviews" if hold else "the rules decide", "hold": hold})
    activity(store, NAME, "investigation.closed", case_id, {"steps": step, "hold": hold, "top": belief.ranked()[0][0], "entropy": round(belief.entropy(), 3), "cost_of_all": round(total_cost + own, 3)}, own)     # each agent has logged its own: this is FRIDAY's
    return {"settled": settled, "known": known, "steps": step, "cost": total_cost, "hold": hold}


def map_reach(store, cfg, platform, case: dict, verdict: dict | None) -> dict:
    """After the verdict: how far does the fault reach? Returns the map (`failure_region`), or {} where none was made.

    The Hunter asks Genie One the related questions again, which costs more than all the rest of a case. So it runs once the
    fault is settled, by the rules or by a person, and only for a fault in how Genie One answered: the correction is proved and
    watched on the questions the map names, and the recall looks for past answers to them. It has a budget of its own."""
    case_id, agent = case["case_id"], "hunter"
    done = lambda: next((f["value"] for f in store.select("findings", {"case_id": case_id, "claim": "failure_region"})), {})      # noqa: E731
    if not verdict or verdict.get("rule") == "known_pattern":          # a known fix has the map of its own case
        return {}
    if region := done():             # a step that is tried again
        return region
    spent = sum(f["cost"] or 0 for f in store.select("findings", {"case_id": case_id}, columns=["cost"]))
    est, skip = float(cfg.get("budget.reach_cost_cap", 2.0)), None
    if verdict["verdict"] != "ai_wrong":
        skip = "nothing_to_map"
    elif health(store, agent)["state"] != "active":
        skip = "agent_suspended"
    elif controls.halted(store):
        skip = "stop_switch_on"
    elif spent + est > float(cfg.get("budget.case_cost_cap", 8.0)):
        skip = "case_budget_reached"
    if skip:
        messages.post(store, case_id, NAME, agent, "skip", {"agent": agent, "reason": skip})
        return {}
    sent = messages.post(store, case_id, NAME, agent, "dispatch", {"cost": est, "after": "verdict"})
    try:
        rows = inspect(store, case_id, agent, ROSTER[agent].execute(Ctx(store, cfg, platform, case)))
    except (*TRANSIENT, LostLease, WriteConflict):
        raise
    except Exception as exc:          # the verdict stands without a map: the draft says that the reach was not measured
        store.delete("findings", {"case_id": case_id, "agent": agent})
        strike(store, case_id, agent, "crashed", "run_discarded", {"error": type(exc).__name__})
        return {}
    messages.post(store, case_id, agent, NAME, "report", {"claims": [r["claim"] for r in rows], "detail": _detail(rows), "after": "verdict"},
                  confidence=max([r["confidence"] for r in rows], default=None), cost=sum(r["cost"] or 0 for r in rows), reply_to=sent)
    return done()


def _order(belief, agents: list[str], favourite: str | None) -> list[str]:
    """Experiments in the order worth running: gain per cost, free ones first on ties, the playbook's pick ahead of its peers."""
    def score(a):
        e = reasoning.EXPERIMENTS[a]
        return (a == favourite and not e["after"], belief.gain(a) / (e["cost"] + 0.05), -e["cost"])
    done, out, left = set(), [], list(agents)
    while left:      # respect what must run first
        ready = [a for a in left if all(d in done or d not in agents for d in reasoning.EXPERIMENTS[a]["after"])] or left
        pick = max(ready, key=score)
        out.append(pick)
        done.add(pick)
        left.remove(pick)
    return out


def _skip_reason(store, cfg, ctx, belief, agent: str, spent: float, est: float) -> str | None:
    if controls.halted(store) and est > 0:
        return "stop_switch_on"
    if est > 0 and spent + est > float(cfg.get("budget.case_cost_cap", 8.0)) and agent != "verifier":
        return "case_budget_reached"
    if agent == "analyst":
        (_, p) = belief.ranked()[0]
        open_cause = bool(ctx.first("answer_incorrect")) and not ctx.first("context_cause")
        if not open_cause and p >= cfg.threshold("deep_dive_below", 0.75) and belief.entropy() <= cfg.threshold("deep_dive_entropy", 1.5):
            return "cause_already_settled"
        if not (cfg.flag("hosted_models") or cfg.flag("genie_code_task") or cfg.sim):
            return "no_model_or_genie_code"
    return None


def _detail(rows: list[dict]) -> str:
    for r in rows:
        v = r["value"] or {}
        for key in ("sub_cause", "kind", "hypothesis", "reason", "direction", "source", "reach"):
            if isinstance(v.get(key), str) and v[key]:
                return v[key]
    return ""


def _snapshot(store, case_id: str, step: int, after: str, belief) -> None:
    _local.snapshots.append({"belief_id": util.new_id("blf"), "case_id": case_id, "step": step, "after": after,
                             "posterior": {h: round(v, 4) for h, v in belief.p.items()}, "entropy": round(belief.entropy(), 4),
                             "top": belief.ranked()[0][0], "time": util.iso()})


def _challenge(store, case_id: str, belief, open_to_run: list[str], broken: bool = False) -> list[str]:
    """Red team the leading explanation: what on the board rules out each strong alternative?

    `broken`: the Sceptic's test overturned the leading explanation, so nothing is ruled out in its favour. A test it survived
    clears nothing by itself: it is one attempt that failed.
    `open_to_run` are the agents that have settled nothing yet: only their experiments could still tell two causes apart."""
    could_show = ["status"] + [v for a in ROSTER if ROSTER[a].built if a not in AFTER_VERDICT for v in reasoning.EXPERIMENTS[a]["variables"]]
    ranked = belief.ranked()
    leader = ranked[0][0]
    for alt, p_alt in ranked[1:3]:
        if p_alt < 0.05:
            continue
        variable, would = max(((v, max(reasoning.LIKELIHOOD[v], key=lambda o: reasoning.LIKELIHOOD[v][o][alt] - reasoning.LIKELIHOOD[v][o][leader]))
                               for v in could_show), key=lambda vo: reasoning.LIKELIHOOD[vo[0]][vo[1]][alt] - reasoning.LIKELIHOOD[vo[0]][vo[1]][leader])
        asked = messages.post(store, case_id, NAME, "all", "challenge", {"against": leader, "alternative": alt, "p": round(p_alt, 3), "would_show": f"{variable}: {would}"})
        if sep := _ruled_out(belief, alt, leader, broken):
            messages.post(store, case_id, "board", NAME, "rebuttal", {"outcome": "refuted", "alternative": alt, "by": f"{sep[0]}: {sep[1]}", "log_odds": sep[2]}, reply_to=asked)
        elif needs := belief.would_separate(alt, leader, open_to_run):
            messages.post(store, case_id, "board", NAME, "rebuttal", {"outcome": "untestable", "alternative": alt, "needs": needs}, reply_to=asked)
        else:
            messages.post(store, case_id, "board", NAME, "rebuttal", {"outcome": "stands", "alternative": alt}, reply_to=asked)
    return ["alternative_not_ruled_out"] if _still_open(belief, broken) else []


def _ruled_out(belief, alternative: str, leader: str, broken: bool) -> tuple | None:
    """What on the board speaks clearly for the leader and against this alternative, or None."""
    sep = belief.separates(alternative, leader)
    return sep if sep and sep[2] >= 1.0 and not broken else None


def _still_open(belief, broken: bool) -> bool:
    """Is one of the two strongest alternatives likely enough to matter, with nothing that rules it out?"""
    (leader, _), *others = belief.ranked()[:3]
    return any(p >= 0.25 and not _ruled_out(belief, alt, leader, broken) for alt, p in others)


def _broken(findings: list[dict]) -> bool:
    return any(f["claim"] == "sceptic_test" and f["value"].get("outcome") == "broke" for f in findings)


def _agrees(cfg, belief, v: dict) -> bool:
    """Does the belief go along with the verdict? Unless it is sure of another cause, it does. The wrong agent reads its own table, so the
    wrong table is no other cause."""
    top, p = belief.ranked()[0]
    return (top, v["sub_cause"]) == ("ai_wrong:wrong_source", "wrong_agent") or top == reasoning.hypothesis_of(v["verdict"], v["sub_cause"]) or reasoning.verdict_of(top)[0] == v["verdict"] and v["verdict"] != "ai_wrong" or p < cfg.threshold("dissent_belief", 0.8)


def _doubted(cfg, belief, v: dict, broken: bool) -> bool:
    """Would the belief send this verdict to a person?"""
    return _still_open(belief, broken) or not _agrees(cfg, belief, v)


def _about(ctx) -> dict:
    """What the holds need to know that is no finding: the answer's text, the metric's name, the segment, and how much conversation came before."""
    return {"turn": ctx.turn, "metric": ctx.context().metric, "segment": ctx.asked().segment or ctx.context().segment, "turns_used": ctx.asked().turns_used or 1, "own_period": ctx.names_its_period() is True}


def _compare(store, cfg, case, belief, findings, settled, decided: dict | None = None, plain=None) -> list[str]:
    """The rules decide. FRIDAY only says whether its belief agrees, and sends real disagreement to a person. `plain` is the belief
    without what was learned: where only that one disagrees, it is the one that speaks."""
    v = decided or engine.decide(findings, engine.active_rules(store), precedents=precedents.for_case(store, case), review_threshold=cfg.threshold("review_confidence", 0.7))
    said = reasoning.said_by_rules(v["verdict"], v["sub_cause"])
    if plain is not None and _agrees(cfg, belief, v) and not _agrees(cfg, plain, v):
        belief = plain
    top, p = belief.ranked()[0]
    hold = []
    if settled or _agrees(cfg, belief, v):
        messages.post(store, case["case_id"], NAME, "rules", "consensus", {"verdict": v["verdict"], "sub_cause": v["sub_cause"], "rule": v["rule"], "p": round(belief.p.get(reasoning.hypothesis_of(v["verdict"], v["sub_cause"]), 0.0), 3)})
    else:
        messages.post(store, case["case_id"], NAME, "reviewer", "dissent", {"rules": said, "belief": top, "p": round(p, 3), "rule": v["rule"]})
        hold.append("belief_disagrees_with_rules")
    lesson = None if settled else learning.lesson_for(store, belief.seen, said)
    if lesson:
        messages.post(store, case["case_id"], NAME, "reviewer", "escalate", {"to": "a person", "reason": "a verdict like this was overturned before", "truth_then": lesson["truth"]})
        hold.append("matches_overturned_verdict")
    return hold


def _brief(store, cfg, platform, case_id, belief, findings, hold) -> float:
    """A short brief for the person who reviews the case. Written by a hosted model, read only by people. Returns what the call cost."""
    if not cfg.flag("hosted_models"):
        return 0.0
    facts = {"belief": [[h, round(p, 3)] for h, p in belief.ranked()[:4]], "claims": sorted({f["claim"] for f in findings}), "hold": hold, "entropy": round(belief.entropy(), 2)}
    _, info = llm.ask(store, cfg, platform, NAME, case_id, "brief", PROMPT.read_text(), facts, BRIEF_SCHEMA)
    if info["status"] in ("injection", "off_schema", "unparsed"):
        strike(store, case_id, NAME, "model_output_" + info["status"], "output_discarded", {"model": info["model"]}, severity="note")
    return float(info.get("cost") or 0)


def must_review(store, case_id: str) -> list[str]:
    """Why FRIDAY wants a person on this case, if it does. Read by the verdict step."""
    rows = store.select("messages", {"case_id": case_id, "kind": "handoff"}, order="seq desc", limit=1)
    return (rows[0]["payload"].get("hold") or []) if rows else []
