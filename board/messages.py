"""The agent board: how agents talk to each other, and how people watch them do it.

A message is typed. Its payload holds numbers, booleans and identifiers only,
checked on the way in, so text taken from a question, a table or a model can
never ride from one agent to the next as an instruction. The board a person
reads is rendered from these typed messages (`render`). Model-written reasoning
is kept apart in the restricted `deliberations` table: people with reviewer
rights may read it, and no agent ever does.
"""
from __future__ import annotations

import re
import threading
from contextlib import contextmanager

from core import util

KINDS = {
    "plan": "FRIDAY lays out the investigation",
    "dispatch": "FRIDAY sends an agent to run an experiment",
    "report": "an agent reports its typed findings",
    "belief": "FRIDAY updates its belief over the candidate causes",
    "skip": "FRIDAY decides an experiment is not worth its cost",
    "objection": "an agent questions a colleague's finding",
    "answer": "the colleague answers from the evidence on the board",
    "challenge": "FRIDAY argues against its own leading explanation",
    "rebuttal": "the evidence that answers a challenge",
    "escalate": "the case goes deeper, or to a person",
    "consensus": "belief and rules agree",
    "dissent": "belief and rules disagree, so a person decides",
    "guard": "FRIDAY stopped an agent stepping outside its charter",
    "learn": "something was added to memory",
    "handoff": "the investigation is closed and passed on",
}
_ID = re.compile(r"^[A-Za-z0-9_.:\-/% ]{0,120}$")


class MessageError(ValueError):
    pass


def _check(name, v, depth=0):
    if v is None or isinstance(v, (bool, int, float)):
        return
    if isinstance(v, str):
        if not _ID.fullmatch(v):
            raise MessageError(f"{name}: free text is not allowed on the board")
        return
    if isinstance(v, (list, tuple)) and depth < 2:
        if len(v) > 40:
            raise MessageError(f"{name}: too many items")
        for x in v:
            _check(name, x, depth + 1)
        return
    if isinstance(v, dict) and depth < 2:
        for k, x in v.items():
            _check(f"{name}.{k}", k, depth + 1)
            _check(f"{name}.{k}", x, depth + 1)
        return
    raise MessageError(f"{name}: unsupported value")


def post(store, case_id: str | None, sender: str, recipient: str, kind: str, payload: dict | None = None,
         confidence: float | None = None, cost: float = 0.0, reply_to: str | None = None) -> str:
    if kind not in KINDS:
        raise MessageError(f"unknown message kind {kind!r}")
    for who in (sender, recipient):
        if not _ID.fullmatch(who or ""):
            raise MessageError("sender and recipient must be agent names")
    payload = payload or {}
    for k, v in payload.items():
        _check(k, v)
    mid = util.new_id("msg")
    start, buf = getattr(_local, "buffers", {}).get((id(store), case_id)) or (0, None)
    seq = start + len(buf) if buf is not None else store.count("messages", {"case_id": case_id}) if case_id else 0
    row = {"message_id": mid, "case_id": case_id, "seq": seq, "time": util.iso(), "sender": sender, "recipient": recipient,
           "kind": kind, "payload": payload, "confidence": confidence, "cost": round(cost, 4), "reply_to": reply_to}
    if buf is not None:
        buf.append(row)
    else:
        store.insert("messages", row)
    return mid


_local = threading.local()


@contextmanager
def buffered(store, case_id: str, start: int = 0):
    """Hold one investigation's messages in memory and write them in a single statement. `start`: how many the case has already.

    An investigation posts 20 to 30 messages. Written one at a time that is 50 or more round trips to
    the warehouse; buffered it is one. The buffer is per thread, so parallel workers do not mix threads.
    """
    if not hasattr(_local, "buffers"):
        _local.buffers = {}
    key = (id(store), case_id)
    _local.buffers[key] = start, []
    try:
        yield
    except BaseException as exc:
        rows = _local.buffers.pop(key)[1]
        if type(exc).__name__ != "LostLease":       # a worker that lost the case writes nothing more about it
            store.insert("messages", rows)
        raise
    else:
        store.insert("messages", _local.buffers.pop(key)[1])


def _w(v) -> str:
    text = str(v if v is not None else "")
    for raw, nice in (("cause:", ""), ("supports:", ""), ("ai_wrong:", "AI wrong · "), ("ai_wrong", "AI wrong"), ("no_fault", "nobody at fault")):
        text = text.replace(raw, nice)
    return text.replace("_", " ")


def _pct(v) -> str:
    return f"{round(float(v or 0) * 100)}%"


def render(m: dict) -> str:
    """One plain sentence for a person. Built from the typed payload; never fed back to an agent."""
    p, k = m.get("payload") or {}, m["kind"]
    if k == "plan":
        why = {"playbook": "a playbook learned from earlier cases like this", "information_gain": "expected information gain per unit of cost",
               "precedent": "a binding precedent", "known_pattern": "a fix that already shipped for this pattern"}.get(p.get("reason"), "expected information gain")
        return f"Plan: {', '.join(_w(s) for s in p.get('steps', []))}. Ordered by {why}. Leading prior: {_w(p.get('top'))} at {_pct(p.get('p'))}."
    if k == "dispatch" and p.get("after") == "verdict":
        return f"{_w(m['recipient']).capitalize()}, the verdict stands: find out how far this reaches, for at most {p.get('cost') or 0:.2f} cost units."
    if k == "dispatch":
        if (p.get("gain") or 0) < 0.005:
            return f"{_w(m['recipient']).capitalize()}, run for the record: it will not change the leading cause, but the case file needs what you find." + (f" About {p.get('cost', 0):.2f} cost units." if p.get("cost") else "")
        return f"{_w(m['recipient']).capitalize()}, run your experiment. Expected gain {p.get('gain', 0):.2f} bits" + (f" for about {p.get('cost', 0):.2f} cost units." if p.get("cost") else ", at no cost.")
    if k == "report":
        return f"Found: {', '.join(_w(c) for c in p.get('claims', [])) or 'nothing'}" + (f" ({_w(p['detail'])})." if p.get("detail") else ".")
    if k == "belief":
        return f"Belief now: {_w(p.get('top'))} {_pct(p.get('p'))}, then {_w(p.get('runner_up'))} {_pct(p.get('p2'))}. Uncertainty {p.get('entropy', 0):.2f} bits ({p.get('moved', 0):+.2f})."
    if k == "skip":
        return f"Skipping {_w(p.get('agent'))}: {_w(p.get('reason'))}."
    if k in ("objection", "answer"):
        from agents.friday import crossexam
        return crossexam.objection(p) if k == "objection" else crossexam.answer(p)
    if k == "challenge":
        return f"Challenge: if this were {_w(p.get('alternative'))} and not {_w(p.get('against'))}, the board would show {_w(p.get('would_show'))}. Does it?"
    if k == "rebuttal":
        return {"refuted": f"No. {_w(p.get('by'))} rules out {_w(p.get('alternative'))}.", "stands": f"It cannot be ruled out: nothing on the board separates it from {_w(p.get('alternative'))}.",
                "untestable": f"That experiment has not run, so {_w(p.get('alternative'))} stays open."}.get(p.get("outcome"), "No answer.")
    if k == "escalate":
        return f"Escalating to {_w(p.get('to'))}: {_w(p.get('reason'))}."
    if k == "consensus":
        return f"Agreed. The rules say {_w(p.get('verdict'))}{' · ' + _w(p['sub_cause']) if p.get('sub_cause') else ''} (rule {_w(p.get('rule'))}); belief gives it {_pct(p.get('p'))}."
    if k == "dissent":
        return f"Disagreement. The rules say {_w(p.get('rules'))}, belief favours {_w(p.get('belief'))} at {_pct(p.get('p'))}. A person decides."
    if k == "guard":
        return f"Stopped {_w(p.get('agent'))}: {_w(p.get('rule'))}. Action: {_w(p.get('action'))}."
    if k == "learn":
        if p.get("what") == "proposal":
            return f"Proposed a change to {_w(p.get('scope'))}, replayed on {p.get('n', 0)} past verdicts. An admin decides."
        return f"Learned from {'an' if _w(p.get('what'))[:1] in 'aeiou' else 'a'} {_w(p.get('what'))} in {_w(p.get('scope'))}: the cause was {_w(p.get('truth'))}. {p.get('n', 0)} confirmed cases in memory."
    if k == "handoff":
        return f"Investigation closed after {p.get('steps', 0)} steps, {p.get('cost', 0):.2f} cost units. Next: {_w(p.get('next'))}."
    return k
