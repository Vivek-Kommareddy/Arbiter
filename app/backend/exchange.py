"""What the agents said to each other about one case, arranged so that a person can follow it.

The thread is 30 to 40 typed messages, and most of them are FRIDAY keeping its books. Three things are worth reading: what each
agent found and how far that moved the belief, who questioned whom and who gave way, and where the leading explanation changed.
All of it is counted from the messages, the belief after each step and the typed findings. Nothing here is a judgement.
"""
from __future__ import annotations

from collections import defaultdict

from agents.friday import crossexam
from core import dossier, util
from core.dossier import GAP_PART, W, called, many, the

STILL = 0.03            # a step that moved less than this share of the belief changed nothing worth a line of its own
LEADS, AHEAD = 0.30, 0.10      # an explanation stands out when it holds more than the first and is the second ahead of the next. Below that the order is noise
ROUTINE = ("resolved_request", "no_expectation", "visibility_unknown", "skipped", "source_healthy")       # found and on record, and no news by itself

# What an observation looks like, for "what would have shown" and "what rules it out".
SEEN = {
    "status": {"failed_access": "the question had been refused for lack of access", "failed_other": "the question had ended in an error", "ok": "the question was answered without an error"},
    "context": {"lost": "something set earlier had been dropped", "overcarried": "something changed earlier had been kept", "ambiguous": "the question had more than one reading", "clear": "nothing set earlier was dropped"},
    "visibility": {"scoped": "a policy limited what a person sees", "full": "no policy limits what a person sees", "unknown": "it is not known who may see the tables"},
    "verifier": {"incorrect": "the independent check gave another figure", "correct": "the independent check gave the same figure", "unverifiable": "the figure could not be checked"},
    "units": {"scale": "the figure was right and its unit or scale wrong", "none": "the unit was right"},
    "forensic": {**{k: f"the statement had departed from the certified route in its {GAP_PART[k].lower()}" for k in ("source", "measure", "window", "aggregate", "filter", "join")}, "agent": "another agent had answered", "unclear": "the statement could be read only in part",
                 "none": "the statement follows the certified route", "unavailable": "there was no statement to read"},
    "source": {"unhealthy": "a table behind the answer had not been sound", "healthy": "the tables behind the answer were sound", "unknown": "the state of the tables is not known"},
    "definitions": {"dual": "the metric had more than one certified definition", "single": "there is one certified definition"},
    "definition": {"other": "the figure followed another certified definition", "default_or_none": "no other definition gives the answer's figure"},
    "reconcile": {"answer_side": "the answer did not agree with its own parts", "check_side": "the certified figure did not agree with its own parts", "holds": "the figure agrees with its own parts", "untested": "the parts were not added up"},
    "expectation": {"stated": "the person had said what they expected", "none": "the person did not say what they expected"},
    "split": {"team_lines": "some teams accepted the answer and others did not", "none": "the teams do not differ"},
    "region": {"wide": "many related questions had failed", "narrow": "a few related questions had failed", "clean": "no related question fails"},
    "repair": {**{f"supports:{k}": f"putting only the {GAP_PART[k].lower()} right had given the certified figure" for k in ("window", "filter", "measure", "aggregate", "join", "source")}, "none_match": "no single change gives the certified figure", "untested": "no change to the query was tried"},
    "variation": {"intermittent": "the answer had varied from run to run", "steady": "the answer is the same every time"}}


def seen(variable: str, outcome: str) -> str:
    """One observation in words, with or without the colon form a message carries it in."""
    if outcome.startswith("cause:"):
        return f'a trial had shown "{called(outcome.split(":")[-1])}"'
    if variable == "cause":
        return "no trial showed a cause"
    if variable == "deep":
        return "no other explanation that was tried could be borne out" if outcome == "inconclusive" else f'a test had borne out "{called(outcome.removeprefix("supports:"))}"'
    return SEEN.get(variable, {}).get(outcome) or f"{W(variable)}: {W(outcome)}"


def _seen(text) -> str:
    variable, _, outcome = str(text or "").partition(": ")
    return seen(variable, outcome)


def _q(h) -> str:
    return f'"{called(h)}"' if h else "nothing yet"


def _pc(v) -> str:
    return f"{float(v or 0):.0%}"


def says(m: dict, findings=()) -> str:
    """One message as a sentence, with every code in words. `findings` are those of its case: what an answer rests on. The report of an agent is said by its findings instead (`story`)."""
    p, k = m.get("payload") or {}, m["kind"]
    if k == "plan":
        why = {"playbook": "what settled earlier cases like this one comes first", "precedent": "a ruling covers this case, so only what the record needs is run", "known_pattern": "a fix for this was sent before, so only what the record needs is run"}
        return f"{many(len(p.get('steps') or []), 'agent')} in the plan, {the((p.get('steps') or ['nobody'])[0])} first: {why.get(p.get('reason'), 'the test that should settle most for its cost comes first')}. At the start {_q(p.get('top'))} is the likeliest, with {_pc(p.get('p'))}."
    if k == "dispatch" and p.get("after") == "verdict":
        return f"Goes to {the(m['recipient'])}. The verdict stands, and it is to find out how far the fault reaches."
    if k == "dispatch":
        return f"Goes to {the(m['recipient'])}. " + ("No change to the explanation in front is expected from it, and the record needs what it finds." if (p.get("gain") or 0) < 0.005 else "Its test should remove some of the doubt.")
    if k == "belief":
        return f"In front: {_q(p.get('top'))} with {_pc(p.get('p'))}, then {_q(p.get('runner_up'))} with {_pc(p.get('p2'))}."
    if k == "skip":
        return f"{the(p.get('agent'), True)} is not sent: " + {"cannot_change_the_outcome": "nothing it could find would change the outcome.", "agent_suspended": "it is suspended.", "case_budget_reached": "the budget for this case is spent.",
                                                                      "nothing_to_map": "the answer was not found wrong, so there is no reach to map.", "cause_already_settled": "the cause is settled.", "stop_switch_on": "everything is stopped.",
                                                                      "no_model_or_genie_code": "it has neither a model nor a checker to work with."}.get(p.get("reason"), f"{W(p.get('reason'))}.")
    if k == "objection":
        return crossexam.objection(dossier.spoken(p))
    if k == "answer":
        return dossier.reply(p, findings)
    if k == "challenge":
        return f"If it were {_q(p.get('alternative'))} and not {_q(p.get('against'))}, one would expect that {_seen(p.get('would_show'))}. Is that so?"
    if k == "rebuttal":
        return {"refuted": f"No: {_seen(p.get('by'))}. That speaks against {_q(p.get('alternative'))}.", "stands": f"Nothing on the board tells the two apart. {_q(p.get('alternative'))} stays possible.",
                "untestable": f"{the(p['needs'], True) if p.get('needs') else 'The agent that could tell'} has not settled it, so {_q(p.get('alternative'))} stays possible."}.get(p.get("outcome"), "No answer came.")
    if k == "escalate":
        return "To a person: " + ("a verdict like this one was corrected before. The cause then was " + _q(p["truth_then"]) + "." if p.get("truth_then") else f"{W(p.get('reason'))}.")
    if k == "consensus" and p.get("verdict") == "unresolved":         # what was found settles it for no rule. A fix that was sent before may still name the cause afterwards
        return "From what was found the rules settle nothing, and nothing in the belief speaks strongly against that."
    if k == "dissent" and p.get("rule") == "none":                     # kept in a form for counting, as if nobody had been at fault
        return f"From what was found the rules settle nothing, and the belief says {_q(p.get('belief'))}, with {_pc(p.get('p'))}. A person decides."
    if k == "consensus":
        return f"The rules say {_q(p.get('sub_cause') or p.get('verdict'))}, and nothing in the belief speaks strongly against it."
    if k == "dissent":
        return f"The rules say {_q(p.get('rules'))} and the belief says {_q(p.get('belief'))}, with {_pc(p.get('p'))}. A person decides."
    if k == "guard":
        return f"{the(p.get('agent'), True)} was held to its charter: " + {"confidence_above_record": "it was surer than its record allows, so its confidence was lowered.", "out_of_charter_claim": "it posted a kind of finding it may not post, and that was removed.",
                                                                                  "evidence_points_nowhere": "its evidence points at nothing that exists, so the finding was removed.", "over_budget": "it spent more than it may on one case, which was noted.", "crashed": "it failed during the run, and what it wrote was removed.",
                                                                                  "contradiction": "two findings contradict each other, so a person reads the case."}.get(p.get("rule"), f"{W(p.get('rule'))}.")
    if k == "learn":
        if p.get("what") == "proposal":
            return f"A change to {W(p.get('scope'))} is proposed, tried on {many(p.get('n') or 0, 'past verdict')}. An admin decides."
        how = {"overturned verdict": "A person corrected the verdict", "confirmed case": "The cause is confirmed"}.get(W(p.get("what")), "Learned")
        return f"{how}: {_q(p.get('truth'))}" + (f", in {W(p.get('scope'))}" if p.get("scope") not in (None, "", "*", "all domains") else "") + f". {many(p.get('n') or 0, 'confirmed case')} in memory."
    if k == "handoff":
        return f"Closed after {many(p.get('steps') or 0, 'step')}. " + ("A person reads it before anything is drafted." if p.get("hold") else "The fixed rules give the verdict.")
    return f"{W(k).capitalize()}."


def _shift(a: dict, b: dict) -> float:
    """The share of the belief that moved from some explanations to others."""
    return sum(abs(b.get(h, 0.0) - a.get(h, 0.0)) for h in set(a) | set(b)) / 2


def stands_out(posterior: dict) -> str | None:
    """The explanation that stands out, or None while several are about as likely."""
    (one, p), (_, q) = (*sorted(posterior.items(), key=lambda kv: -kv[1]), (None, 0.0), (None, 0.0))[:2]
    return one if p > LEADS and p - q >= AHEAD - 1e-9 else None


def lead_changes(beliefs: list[dict]) -> dict[int, bool]:
    """{position: whether that step put another explanation in front}. One that stands out stays in front until another one does: a step
    that only brings several close together, or puts one narrowly ahead, has changed nothing yet."""
    front, out = stands_out(beliefs[0]["posterior"]) if beliefs else None, {}
    for n, b in enumerate(beliefs[1:], 1):
        now = stands_out(b["posterior"])
        out[n] = now is not None and now != front
        front = now or front
    return out


def _top(b: dict) -> dict:
    h = b["top"]
    return {"cause": h, "p": round(b["posterior"].get(h, 0.0), 3)}


def story(rows: list[dict], beliefs: list[dict], findings: list[dict]) -> dict:
    """{turns, exchanges, turning, quiet}: what each agent found and moved, who questioned whom, where the lead changed."""
    of, replies = defaultdict(list), {m["reply_to"]: m for m in rows if m["reply_to"]}
    for f in findings:
        of[f["agent"]].append(f)
    led = lead_changes(beliefs)
    step = {b["after"]: (a, b, led[n]) for n, (a, b) in enumerate(zip(beliefs, beliefs[1:]), 1)}
    turns = []
    for m in rows:
        if m["kind"] != "report":
            continue
        agent = m["sender"]
        news = [dossier.describe(f, findings) for f in of[agent] if f["claim"] not in (*ROUTINE, "experiment", "sql_part", "gap_part")]
        rest = [dossier.describe(f, findings) for f in of[agent] if f["claim"] in ROUTINE]
        trials = [{"sentence": dossier.trial(f["value"] or {}), "outcome": (f["value"] or {}).get("outcome")} for f in of[agent] if f["claim"] == "experiment"]
        clear = (True, True)
        t = {"message_id": m["message_id"], "agent": agent, "found": news or rest[:1], "trials": trials, "cost": m["cost"] or 0.0, "time": m["time"], "before": None, "after": None, "moved": 0.0, "changed": False}
        if agent in step:
            a, b, new = step[agent]
            t.update(before=_top(a), after=_top(b), moved=round(_shift(a["posterior"], b["posterior"]), 3), changed=new)
            clear = (stands_out(a["posterior"]), stands_out(b["posterior"]))
        elif (m["payload"] or {}).get("after") == "verdict" and beliefs:         # the Hunter: nothing is believed otherwise for it
            t.update(before=_top(beliefs[-1]), after=_top(beliefs[-1]))
        t["quiet"] = not news and not any(x["outcome"] == "supports" for x in trials) and t["moved"] < STILL and not t["changed"]
        t["sentence"] = _moved(t, *clear)
        turns.append(t)
    exchanges = []
    for m in rows:
        if m["kind"] not in ("objection", "challenge"):
            continue
        r = replies.get(m["message_id"])
        p, back = m["payload"] or {}, (r or {}).get("payload") or {}
        outcome = back.get("outcome") or "unanswered"
        gave = m["recipient"] if outcome == "conceded" else m["sender"] if outcome in ("upheld", "refuted") else None
        exchanges.append({"message_id": m["message_id"], "kind": m["kind"], "from": m["sender"], "to": m["recipient"], "asks": says(m), "by": (r or {}).get("sender"), "answers": says(r, findings) if r else None, "outcome": outcome, "gave_way": gave,
                          "about": p.get("alternative"), "sentence": _ended(m, outcome)})
    turning = [{"agent": t["agent"], "from": t["before"], "to": t["after"], "sentence": t["sentence"], "evidence": t["found"][:2] or [x["sentence"] for x in t["trials"][:1]]} for t in turns if t["changed"]]
    ends = None if not beliefs else "Still open: no explanation stands out." if not stands_out(beliefs[-1]["posterior"]) else \
        None if any(led.values()) else "The explanation that stood out at the start is the one that stands out at the end."
    return {"turns": turns, "exchanges": exchanges, "turning": turning, "ends": ends, "quiet": [t["agent"] for t in turns if t["quiet"]]}


def _moved(t: dict, was_clear, is_clear) -> str | None:
    a, b = t["before"], t["after"]
    if not a:
        return None
    if t["changed"]:
        return f"This put {_q(b['cause'])} in front, with {_pc(b['p'])}. " + (f"Before it was {_q(a['cause'])}, with {_pc(a['p'])}." if was_clear else "Before that no explanation stood out.")
    if t["moved"] < STILL:
        return "This did not move the belief."
    if not is_clear:
        return f"Still open: no explanation stands out. The likeliest is {_q(b['cause'])}, with {_pc(b['p'])}."
    if a["cause"] != b["cause"]:
        return f"{_q(b['cause'])} is in front again, with {_pc(b['p'])}."
    way = "more" if b["p"] > a["p"] else "less"
    return f"This made {_q(b['cause'])} {way} likely: from {_pc(a['p'])} to {_pc(b['p'])}." if abs(b["p"] - a["p"]) >= 0.01 else f"{_q(b['cause'])} stays in front with {_pc(b['p'])}. What changed is the order behind it."


def _ended(m: dict, outcome: str) -> str:
    to, by = f"{the(m['recipient'], True)}", f"{the(m['sender'])}"
    if m["kind"] == "challenge":
        other = _q((m["payload"] or {}).get("alternative"))
        return {"refuted": f"The doubt was answered: {other} is ruled out.", "stands": f"The doubt stands: {other} is still possible.", "untestable": f"The doubt stands: nothing that ran could rule out {other}."}.get(outcome, "Nobody answered.")
    return {"conceded": f"{to} gave way.", "upheld": f"{to} stood by it and showed why.", "open": f"It stayed open. Nothing on the board settles it between {the(m['recipient'])} and {by}."}.get(outcome, "Nobody answered.")


# ---- what is going on now ------------------------------------------------------------------------------------------------
def live(store) -> dict:
    """{now, next, waiting, usual_ms}: the cases being investigated at this moment with what each agent has found so far, and what
    waits behind them. The thread itself is written when an investigation ends, so this is read from the findings."""
    rows = store.select("work", {"state": ("in", ["leased", "queued"]), "kind": "advance"}, columns=["subject", "state", "attempts", "priority", "updated_at", "created_at", "waiting_on"])
    at_work = {r["subject"]: r for r in rows if r["state"] == "leased"}
    cases = {c["case_id"]: c for c in store.select("cases", {"case_id": ("in", sorted(at_work))}, columns=["case_id", "state", "domain", "trigger", "opened_at"])} if at_work else {}
    found = defaultdict(list)
    for f in store.select("findings", {"case_id": ("in", sorted(cases))}, order="created_at asc") if cases else []:
        found[f["case_id"]].append(f)
    now = []
    for cid, c in cases.items():
        done = list(dict.fromkeys(f["agent"] for f in found[cid]))
        last = next((dossier.describe(f, found[cid]) for f in reversed(found[cid]) if f["claim"] not in (*ROUTINE, "sql_part", "gap_part")), None)
        now.append({"case_id": cid, "state": c["state"], "domain": c["domain"], "trigger": c["trigger"], "since": at_work[cid]["updated_at"], "attempts": at_work[cid]["attempts"], "agents": done, "last": last})
    queued = [r for r in rows if r["state"] == "queued"]
    took = sorted(r["duration_ms"] or 0 for r in store.select("work_runs", {"finished_at": (">=", util.ago(days=7)), "result": ("!=", "postponed")}, columns=["duration_ms", "statements"]) if (r["statements"] or 0) > 50)
    return {"now": sorted(now, key=lambda r: r["since"] or ""), "waiting": sum(not r["waiting_on"] for r in queued), "held_up": sum(bool(r["waiting_on"]) for r in queued), "usual_ms": took[len(took) // 2] if took else None}


# ---- what each agent was worth --------------------------------------------------------------------------------------------
def contribution(store, case_ids: list[str] | None = None) -> dict[str, dict]:
    """Per agent, over the verdicts that stand in these cases (all there are when none are named): in how many its findings were what the verdict rests on, in how many they spoke
    against it, in how many it moved the lead to the cause the verdict names, and how many corrected verdicts rested on it."""
    if case_ids is not None and not case_ids:
        return {}
    about = {"case_id": ("in", case_ids)} if case_ids else {}
    verdicts = {v["case_id"]: v for v in store.select("verdicts", {"superseded": False, **about}, columns=["case_id", "verdict", "sub_cause", "support", "rule", "review_outcome"], order="created_at asc")}
    who = defaultdict(lambda: defaultdict(set))
    for f in store.select("findings", about, columns=["case_id", "agent", "claim"]):
        who[f["case_id"]][f["claim"]].add(f["agent"])
    out = defaultdict(lambda: {"cases": 0, "used": 0, "against": 0, "turned": 0, "claims": defaultdict(int)})
    for cid, v in verdicts.items():
        side = v["support"] or {}
        for a in {a for names in who[cid].values() for a in names}:
            out[a]["cases"] += 1
        for key in ("for", "against"):
            claims = {str(c).split(".")[0] for c in side.get(key) or []}
            for a in {a for c in claims for a in who[cid].get(c, ())}:
                out[a]["used" if key == "for" else "against"] += 1
            if key == "for":
                for c in claims:
                    for a in who[cid].get(c, ()):
                        out[a]["claims"][c] += 1
    steps = defaultdict(list)
    for b in store.select("beliefs", about, columns=["case_id", "step", "after", "posterior"], order="step asc"):
        steps[b["case_id"]].append(b)
    for cid, rows in steps.items():
        v = verdicts.get(cid)
        end = v and (f"{v['verdict']}:{v['sub_cause']}" if v["sub_cause"] else v["verdict"])
        for n, new in lead_changes(rows).items():
            if new and stands_out(rows[n]["posterior"]) == end:
                out[rows[n]["after"]]["turned"] += 1
    return {a: {**{k: x for k, x in r.items() if k != "claims"}, "claims": [{"claim": c, "verdicts": n} for c, n in sorted(r["claims"].items(), key=lambda kv: -kv[1])[:3]]} for a, r in out.items()}
