"""The approval desk as pages: a list that reaches every fix at any size, and one fix open with everything that bears on it.

The list reads only the columns it is filtered and ordered by, orders them the same way every time, and then reads the few
full rows of one page. So the last fix of ten thousand is as easy to reach as the first, and no fix is on two pages.
"""
from __future__ import annotations

import hashlib
from collections import Counter
from datetime import timedelta

from app.backend import views
from core import approvals, controls, dossier, duties, stats, truth, util

ALONE = ("recall_notice", "explanation")            # tells a person something about their own answer: read one by one
LISTS = {"waiting": {"state": "awaiting_approval"}, "held": {"state": "approved"}, "check_at_target": {"state": "check_at_target"},
         "decided": {"decided_at": (">", "1970-01-01T00:00:00Z"), "state": ("!=", "approved")}}
DECIDERS = ("approver", "admin")
CASE = ["case_id", "cause", "sub_cause", "confidence", "priority", "assets", "turn_id"]


def _cases(store, ids: set[str]) -> dict[str, dict]:
    """The cases behind a list. Behind a long one, the open cases in one read and only the rest by name."""
    out = {}
    if len(ids) > 2000:
        out = {c["case_id"]: c for c in store.select("cases", {"state": ("in", list(views.OPEN))}, columns=CASE) if c["case_id"] in ids}
    left = sorted(ids - set(out))
    return {**out, **{c["case_id"]: c for c in (store.select("cases", {"case_id": ("in", left)}, columns=CASE) if left else [])}}


def _group(row: dict) -> str | None:
    """Which fixes may be decided together: the same type, verdict, cause, assets, target and proof. None where one is always
    read by itself, and where the asset is not known: two refusals that both name no table are not about the same one."""
    if row["type"] in ALONE or not row["assets"]:
        return None
    return hashlib.sha256("|".join(map(str, (row["type"], row["verdict"], row["cause"], sorted(row["assets"]), row["target"], row["proof"]))).encode()).hexdigest()[:12]


def short(store, cfg, name: str) -> list[dict]:
    """Every fix of one list, in short: what it is filtered, grouped and ordered by."""
    where = LISTS[name]
    fixes = store.select("fixes", where, columns=["fix_id", "case_id", "type", "target", "state", "cause", "created_at", "decided_at"])
    proofs = {f["fix_id"]: (f["proof"] or {}).get("status") for f in store.select("fixes", {**where, "type": ("in", list(approvals.PROVABLE))}, columns=["fix_id", "proof"])}
    cases = _cases(store, {f["case_id"] for f in fixes})
    # Due from the moment it came to the desk: a reply is written long before, and waits for its corrections.
    came = {a["subject"]: a["time"] for a in store.select("activity_log", {"action": "fix.submitted"}, order="time asc", columns=["subject", "time"])} if name == "waiting" else {}
    given = {a["item_id"]: a for a in store.select("assignments", {"item_type": "fix", "state": "open"})}
    hours, now, out = float(cfg.get("slo.decide_hours", 48)), util.iso(), []
    for f in fixes:
        c, a = cases.get(f["case_id"]) or {}, given.get(f["fix_id"]) or {}
        since = came.get(f["fix_id"]) or f["created_at"]
        due = (a.get("due_at") or util.iso(util.parse_ts(since) + timedelta(hours=hours))) if name == "waiting" and since else a.get("due_at")
        row = {**f, "cause": (f["cause"] or c.get("sub_cause") or c.get("cause") or "").split(":")[-1] or None, "verdict": c.get("cause"), "sub_cause": c.get("sub_cause"), "confidence": c.get("confidence"),
               "priority": c.get("priority"), "assets": c.get("assets") or [], "turn_id": c.get("turn_id"), "proof": proofs.get(f["fix_id"]) or "none", "waiting_since": since if name == "waiting" else None,
               "due_at": due, "overdue": bool(name == "waiting" and due and due < now), "assignee": a.get("assignee")}
        row["group"] = _group(row) if name == "waiting" else None
        out.append(row)
    sizes = Counter(r["group"] for r in out if r["group"])
    for r in out:
        r["group_size"] = sizes[r["group"]] if r["group"] else 1
        r["group"] = r["group"] if r["group_size"] > 1 else None
    return sorted(out, key=_first)


def _first(r: dict) -> tuple:
    """The order of the desk: the weightiest case first, then who has waited longest. The id settles the rest, so a page never shifts."""
    return -(r["priority"] or 0), r["created_at"] or "", r["fix_id"]


def standing_in(store, person: str, at: str | None = None) -> dict[str, str]:
    """Whose work is also on this person's list today: a delegation moves work and gives no right."""
    at = at or util.iso()
    return {str(d["person"]).casefold(): d["person"] for d in store.select("delegations", {"state": "open"})
            if duties.same_person(d["delegate"], person) and d["role"] in DECIDERS and (d["starts_at"] or "") <= at and (not d["ends_at"] or at < d["ends_at"])}


def _left(raw, user: dict, every: list[dict], name: str, order: str, assignee: str | None, overdue: bool, where: dict) -> list[dict]:
    """A list as somebody filtered and ordered it. The page of the list and the way from one open fix to the next both read this."""
    if name not in LISTS or order not in ("priority", "due"):
        raise ValueError("list is one of: " + ", ".join(LISTS) + ". order is priority or due.")
    work_of = {str(user["email"]).casefold(), *standing_in(raw, user["email"])} if assignee == "me" else ()
    mine = {"me": lambda r: str(r["assignee"] or "").casefold() in work_of, "nobody": lambda r: not r["assignee"]}.get(assignee, lambda r: not assignee or duties.same_person(r["assignee"], assignee))
    left = [r for r in every if all(r[k] == v for k, v in where.items() if v and k != "asset") and (not where.get("asset") or where["asset"] in r["assets"]) and (not overdue or r["overdue"]) and mine(r)]
    if order == "due":
        left.sort(key=lambda r: (r["due_at"] or "9", r["fix_id"]))
    elif name == "decided":
        left.sort(key=lambda r: (r["decided_at"] or "", r["fix_id"]), reverse=True)
    return left


def items(store, raw, cfg, user: dict, name: str = "waiting", page: int = 1, page_size: int = 25, order: str = "priority", assignee: str | None = None, overdue: bool = False, **where) -> dict:
    """One page of one list. `store` is what this person may see, `raw` what holds the switches and the assignments."""
    if name not in LISTS:
        raise ValueError("list is one of: " + ", ".join(LISTS) + ". order is priority or due.")
    every = short(store, cfg, name)
    waiting = every if name == "waiting" else None
    work_of = {str(user["email"]).casefold(), *(others := standing_in(raw, user["email"]))}
    mine = lambda r: str(r["assignee"] or "").casefold() in work_of      # noqa: E731
    left = _left(raw, user, every, name, order, assignee, overdue, where)
    some = left[(page - 1) * page_size:page * page_size]
    waiting = waiting if waiting is not None else short(store, cfg, "waiting")
    count = lambda **w: store.count("approvals", w)     # noqa: E731    what is withheld is not found by subtracting one count from another
    return {"items": full(store, some, others), "total": len(left), "page": page, "page_size": page_size, "pages": max(1, -(-len(left) // page_size)),
            "counts": {**{k: len(every) if k == name else store.count("fixes", w) for k, w in LISTS.items()}, "overdue": sum(r["overdue"] for r in waiting), "mine": sum(map(mine, waiting)),
                       "approved_by_person": count(mode="manual", decision="approved"), "approved_auto": count(mode="auto", decision="approved"), "rejected": count(decision="rejected"),
                       "sent_back": count(decision="sent_back")},
            "choices": {k: sorted({r[k] for r in every if r[k]}) for k in ("type", "verdict", "cause", "proof")},
            "outbound": cfg.flag("outbound"), "auto_mode": cfg.flag("auto_mode"), "halted": "Everything is stopped." if controls.stopped(raw) else "Safe mode is on." if controls.safe_mode(raw) else None, "decide_hours": cfg.get("slo.decide_hours", 48),
            "sent_back_reasons": list(approvals.SENT_BACK), "some_withheld": store is not raw}


def full(store, rows: list[dict], others: dict | None = None) -> list[dict]:
    """What a row of the list shows, from the whole fix behind it."""
    if not rows:
        return []
    fixes = {f["fix_id"]: f for f in store.select("fixes", {"fix_id": ("in", [r["fix_id"] for r in rows])})}
    asked = views._questions(store, {r["turn_id"] for r in rows if r["turn_id"]})
    said = {a["fix_id"]: a for a in store.select("approvals", {"fix_id": ("in", list(fixes))}, order="time asc", columns=["fix_id", "decision", "time"])}
    out = []
    for r in rows:
        f = fixes.get(r["fix_id"])
        if f:           # it can have been erased since the list was read
            out.append({**{k: r[k] for k in ("fix_id", "case_id", "type", "cause", "verdict", "sub_cause", "confidence", "priority", "assets", "proof", "created_at", "waiting_since", "due_at", "overdue",
                                             "assignee", "group", "group_size")},
                        **{k: f[k] for k in ("title", "target", "state", "decided_at")}, "taken_back": approvals.taken_back(f), "question": (asked.get(r["turn_id"]) or {}).get("question") or "(source turn past retention)", "decided_by": f["approver"],
                        "decision": (said.get(r["fix_id"]) or {}).get("decision"), "assigned_for": (others or {}).get(str(r["assignee"] or "").casefold()), "digest": approvals.digest(f)})
    return out


# ---- one fix, open -----------------------------------------------------------------------------------------------------
def item(store, raw, cfg, user: dict, fix_id: str, name: str | None = None, order: str = "priority", assignee: str | None = None, overdue: bool = False, **where) -> dict | None:
    """Everything an approver weighs about one fix, or None when it is not there for this person. The list it was opened from,
    with its filters and its order, says which fix is before it and which is next. Without one it is the whole list it stands in."""
    f = store.get("fixes", fix_id)
    case = store.get("cases", f["case_id"]) if f else None
    if not case:
        return None
    own = {"awaiting_approval": "waiting", "approved": "held", "check_at_target": "check_at_target"}.get(f["state"])
    name = name or own
    every = short(store, cfg, name) if name in LISTS else []
    row = next((r for r in every if r["fix_id"] == fix_id), None) or _single(store, cfg, f, case)
    way = _left(raw, user, every, name, order, assignee, overdue, where) if name else []
    place = next((i for i, r in enumerate(way) if r["fix_id"] == fix_id), None)
    others = standing_in(raw, user["email"])
    shown = (full(store, [row], others) or [{}])[0]
    verdict = approvals.current_verdict(store, case["case_id"]) or {}
    claims = truth.report(f["draft"], truth.facts(raw, f)) if f["type"] in truth.TELLING else []
    board = store.select("findings", {"case_id": case["case_id"], "agent": "steward"}, order="created_at asc")
    may, why = _may_decide(raw, cfg, user, f)
    at = lambda i: way[i]["fix_id"] if place is not None and 0 <= i < len(way) else None        # noqa: E731
    policy = approvals.type_policy(cfg, f["type"])
    return {"item": {**shown, "draft": f["draft"], "patch": f["patch"], "patch_sentence": patch_sentence(f["patch"]), "approver": f["approver"], "reason": f["reason"], "handed_off_at": f["handed_off_at"],
                     "watch_until": f["watch_until"], "confidence": verdict.get("confidence", shown.get("confidence")),
                     "policy": {"mode": policy.get("mode") or "manual", "undoable": bool(policy.get("undoable"))}, "auto_checks": approvals.auto_checks(raw, cfg, f) if own == "waiting" else []},
            "case": views.case_rows(store, [case])[0], "proof": proof(f["proof"]), "watch": watch(f["watch_result"], f["state"]), "claims": claims, "unmet": dossier.unmet(claims),
            "conflicts": [{**x["value"], "sentence": conflict(x["value"])} for x in board if x["claim"] == "fix_conflict"] if f["type"] in approvals.PROVABLE else [],
            "blast_radius": next(({**x["value"], "sentence": dossier.describe(x)} for x in reversed(board) if x["claim"] == "blast_radius"), None) if f["type"] in approvals.PROVABLE else None,
            "siblings": [{**{k: x[k] for k in ("fix_id", "type", "title", "state", "cause")}, "taken_back": approvals.taken_back(x)} for x in store.select("fixes", {"case_id": case["case_id"]}, order="created_at asc") if x["fix_id"] != fix_id],
            "after": after(raw, cfg, f, case), "may_decide": may, "why_not": why, "before_id": at(place - 1) if place else None, "next_id": at(place + 1) if place is not None else None,
            "place": {"list": name, "at": place + 1 if place is not None else None, "of": len(way)}}


def _single(store, cfg, f: dict, case: dict) -> dict:
    given = next(iter(store.select("assignments", {"item_type": "fix", "item_id": f["fix_id"], "state": "open"})), {})
    return {**{k: f[k] for k in ("fix_id", "case_id", "type", "created_at")}, "cause": (f["cause"] or case["sub_cause"] or case["cause"] or "").split(":")[-1] or None, "verdict": case["cause"],
            **{k: case[k] for k in ("sub_cause", "confidence", "priority", "turn_id")}, "assets": case["assets"] or [], "proof": (f["proof"] or {}).get("status") or "none", "waiting_since": None,
            "due_at": given.get("due_at"), "overdue": False, "assignee": given.get("assignee"), "group": None, "group_size": 1}


def _may_decide(store, cfg, user: dict, f: dict) -> tuple[bool, str | None]:
    if f["state"] != "awaiting_approval":
        return False, "This fix is not waiting for a decision."
    if not set(user["roles"]) & set(DECIDERS):
        return False, "Only an approver or an admin decides on a fix."
    # Asked only while two people are needed: with that switched off the check itself is logged as an exception, and looking is none.
    why = duties.conflict(store, "fix.decide", f["fix_id"], user["email"], cfg) if duties.two_person(cfg) else None
    return why is None, why and why[0].upper() + why[1:] + "."


def _rate(hits, n) -> float | None:
    return round(hits / n, 3) if n else None


def proof(p: dict | None) -> dict | None:
    """What the test of a fix showed, with its range. A test of few runs shows little, and the range says so."""
    if not p:
        return None
    x, b = p.get("failing") or {}, p.get("benchmark")
    (kb, nb), (ka, na) = (x.get("runs") or {}).get("before") or (0, 0), (x.get("runs") or {}).get("after") or (0, 0)
    low, high = stats.binom_interval(ka, na) if na else (None, None)
    said = {"passed": "The questions that had failed went right more often with the fix", "failed": "The fix did not pass its test", "inconclusive": "The test did not settle whether the fix works", "skipped": "The fix was not tested"}.get(
        p.get("status"), "The state of the test is not known")
    if na and nb:
        said += f": {ka} of {na} runs were right with it, {kb} of {nb} without it"
    said += f" ({p['reason']})." if p.get("reason") else "."
    if b and b.get("total"):
        said += f" Of {b['total']} benchmark questions, {b.get('regressions') or 0} got worse" + (f" and {b['unclear']} could not be judged." if b.get("unclear") else ".")
        if n := b.get("unsettled"):
            said += f" For {n} of them the answers vary so much that the runs did not settle whether {'it' if n == 1 else 'they'} got worse."
    return {"status": p.get("status") or "none", "sentence": said, "before": _rate(kb, nb), "after": _rate(ka, na), "runs": na, "low": low, "high": high, "gain": x.get("gain") if na else None,
            "gain_low": x.get("low") if na else None, "gain_high": x.get("high") if na else None, "p_value": x.get("p_value") if na else None,
            "benchmark": b and {"total": b.get("total") or 0, "before": b.get("before_pass"), "after": b.get("after_pass"), "regressions": b.get("regressions") or 0, "unclear": b.get("unclear") or 0, "unsettled": b.get("unsettled") or 0},
            "reason": p.get("reason"), "caution": p.get("caution"), "questions": len(p.get("questions") or []), "cost": p.get("cost")}


def watch(w: dict | None, state: str | None = None) -> dict | None:
    """What people did after a fix was sent, against questions it does not touch."""
    if not w:
        return None
    said = {"helped": "People had fewer problems after the fix than the untouched questions explain", "harmed": "People had more problems after the fix"}.get(w.get("verdict"), "What people did after the fix does not settle whether it helped")
    if w.get("before") is not None and w.get("after") is not None:
        said += f": {w['before']:.0%} of the reactions were bad before, {w['after']:.0%} after"
    said += f" ({w['note']})." if w.get("note") else "."
    if not w.get("final") and state == "watching":
        said += " The watch goes on."
    return {"verdict": w.get("verdict") or "inconclusive", "sentence": said, **{k: w.get(k) for k in ("note", "before", "after", "control_before", "control_after")}, "other_fixes": w.get("other_fixes") or 0, "final": bool(w.get("final"))}


def patch_sentence(p: dict | None) -> str | None:
    """What the change does, once somebody has made it. The same three or four values the test was run with."""
    if not p:
        return None
    about, to = f"Answers about {dossier.W(p['metric'])}" if p.get("metric") else "Answers to these questions", p.get("to")
    said = {"source": f"read {to}", "measure": f"use its certified measure ({to})", "aggregate": f"are calculated as {dossier.W(to)}", "window": f"cover the period asked for ({dossier.W(p.get('window') or to)})", "agent": f"come from {to}",
            "page": "follow a definition that is written down", "ask": "begin with a question when more than one figure fits", "join": "join on a key that is unique on one side", "filter": "use the filters of the certified definition",
            "unit": "state the unit and scale as they are measured", "context": "keep what was set earlier in the conversation"}.get(p.get("part"))
    return f"{about} {said}." if said else f"{about}: {dossier.W(p.get('part'))} becomes {dossier.W(to)}."


def conflict(v: dict) -> str:
    other = str(v.get("with_definition"))
    return f"Another fix that is under way says something else about {v.get('asset')}: {other}." if other.startswith("fix_") else f"This would contradict the certified definition {other} of {v.get('asset')}."


def after(store, cfg, f: dict, case: dict) -> str:
    """What an approval sets in motion."""
    if f["state"] != "awaiting_approval":
        if gone := approvals.taken_back(f):
            return gone["sentence"]
        return dossier.what_next(cfg, case, approvals.current_verdict(store, case["case_id"]), [f], controls.stopped(store))["sentence"]
    goes = {"reply": "the reply goes to the person who gave the feedback", "follow_up": "the question goes to the person who gave the feedback", "explanation": "the explanation goes to the person who gave the feedback",
            "recall_notice": "the notice goes to the person who used the answer"}.get(f["type"], f"it goes to: {f['target']}")
    halt = "Everything is stopped" if controls.stopped(store) else "Safe mode is on" if controls.safe_mode(store) else None if cfg.flag("outbound") else "Sending is switched off"
    then = {"ontology_page": " Arbiter then watches whether the question goes right.", "agent_instruction": " Arbiter then watches whether the question goes right.", "clarification_rule": " Arbiter then watches whether the question goes right."}.get(f["type"], "")
    if halt:
        return f"If you approve, nothing leaves yet. {halt}: once that changes, {goes}.{then}"
    return f"If you approve, {goes}.{then}" + (" The reply to the person waits until every correction has been sent." if f["type"] not in truth.TELLING else "")


