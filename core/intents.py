"""A step written down before it is taken, so that a step cut short can be finished instead of lost or repeated.

There are no transactions across statements. A step that changes several rows is therefore written to `intents`
first, as a list of effects, then carried out, then marked done. If the worker stops anywhere in between, the next
one finishes the list. That is safe because every effect gives the same result when it runs twice: a new row carries
an id chosen when the step was written down, a change says what the row must still look like, and a log entry has its
own id and time. An effect is data, never a function: {"do": <a name in EFFECTS>, ...arguments}.

`move` is the effect that takes a row from one state to the next. When the row has moved on without us, the step did
not happen: nothing after the move is carried out, so the log never tells of a move that was not made.

    intents.run(store, "case.move", case_id, "act", [move, log])          # write down, carry out, mark done
    intents.replay(store, case_id)                                        # finish what an earlier worker left
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field

from board.schema import TABLES as SCHEMA
from core import util
from core.log import follow
from core.store import StoreError

LATE_MINUTES = 30       # a log entry written later than this after it was planned carries the time it was written

# The tables an effect may write. The append-only tables are reached through `log` alone.
TABLES = {"cases", "verdicts", "clusters", "fixes", "recalls", "work", "breakers", "precedents", "memory"}


def _table(name: str) -> str:
    if name not in TABLES:
        raise StoreError(f"an effect may not write {name}")
    return name


def _insert(store, table: str, row: dict | None = None, rows: list[dict] | None = None) -> None:
    store.insert_absent(_table(table), rows if rows is not None else [row])


def _update(store, table: str, where: dict, values: dict) -> None:
    store.update(_table(table), {k: tuple(v) if isinstance(v, list) else v for k, v in where.items()}, values)


def _move(store, table: str, where: dict, values: dict, stamp: str = "updated_at", again: bool = False) -> bool:
    """Change a row that is still as `where` says, and tell whether this step is the one that changed it."""
    if store.update(_table(table), {k: tuple(v) if isinstance(v, list) else v for k, v in where.items()}, values):
        return True
    # No row matched, or the backend does not say, or the reply was lost on the way: the row itself tells.
    row = store.get(table, where[SCHEMA[table]["key"]])
    if row is None:
        return False
    if all(row[k] == (json.loads(json.dumps(v, default=str)) if isinstance(v, (dict, list)) else v) for k, v in values.items() if not isinstance(v, float)):
        return True
    # Finished later: the move had been made if the row is still where it went. Whoever moves it on finishes this step first.
    # A table that does not keep that time has only its state to say so: what else the step wrote may have been changed since.
    return again and row["state"] == values["state"] and (stamp not in SCHEMA[table]["columns"] or (row[stamp] or "") >= values[stamp])


def _log(store, **entry) -> None:
    _logs(store, [entry])


def _logs(store, entries: list[dict]) -> None:
    """Several entries of one step go out together: on a warehouse each statement is a round trip."""
    rows = []
    for e in entries:
        time, detail = e["time"], e.get("detail") or {}
        if time < util.ago(minutes=LATE_MINUTES):       # finished long after it was planned: a sealed stretch of the log gains no rows
            time, detail = util.iso(), {**detail, "planned_at": time}
        rows.append({"activity_id": e["id"], "time": time, "actor": e["actor"], "action": e["action"], "subject": e.get("subject") or "", "detail": detail, "cost": float(e.get("cost") or 0)})
    store.insert_absent("activity_log", rows)
    for r in rows:
        follow(store, r["action"], r["subject"], r["detail"])


def _enqueue(store, kind: str, subject: str, priority: float = 1.0) -> None:
    from core import queue
    queue.enqueue(store, kind, subject, priority)


def _alert(store, id: str, time: str, kind: str, message: str, subject: str = "") -> None:
    if store.get("alerts", id) is None:
        store.insert_absent("alerts", [{"alert_id": id, "kind": kind, "message": message, "subject": subject, "time": time, "seen": False, "seen_by": None}])
        logging.getLogger("arbiter").warning("alert %s: %s [%s]", kind, message, subject)


EFFECTS: dict = {"insert": _insert, "update": _update, "move": _move, "log": _log, "alert": _alert, "enqueue": _enqueue}     # name -> fn(store, **arguments). An effect must be safe to run twice.


def log(actor: str, action: str, subject: str = "", detail: dict | None = None, cost: float = 0.0, once: str | None = None) -> dict:
    """The effect that writes one entry to the activity log, once, however often it runs. With `once` (what makes the
    event unique) it is one entry even when the whole step is planned a second time."""
    return {"do": "log", "id": "act_" + hashlib.sha256(f"{action}|{subject}|{once}".encode()).hexdigest()[:12] if once else util.new_id("act"), "time": util.iso(), "actor": actor, "action": action, "subject": subject, "detail": detail or {}, "cost": cost}


def alert(kind: str, message: str, subject: str = "") -> dict:
    """The effect that raises one alert, once."""
    return {"do": "alert", "id": util.new_id("alert"), "time": util.iso(), "kind": kind, "message": message, "subject": subject}


@dataclass
class Intent:
    kind: str
    subject: str
    target: str | None              # the state the subject is in once every effect has run
    effects: list = field(default_factory=list)
    intent_id: str = field(default_factory=lambda: util.new_id("int"))
    done: list = field(default_factory=list)
    void: bool = False              # the row had moved on: the step was not taken


def begin(store, kind: str, subject: str, target: str | None, effects: list[dict]) -> Intent:
    """Write a step down. From here on it will be finished, by this worker or the next."""
    unknown = [e.get("do") for e in effects if e.get("do") not in EFFECTS]
    if unknown:
        raise ValueError(f"unknown effect {unknown[0]!r}")
    it = Intent(kind, subject, target, list(effects))
    store.insert("intents", {"intent_id": it.intent_id, "kind": kind, "subject": subject, "target_state": target, "effects": it.effects, "done": [],
                             "state": "open", "created_at": util.iso(), "updated_at": util.iso()})
    return it


def apply(store, intent: Intent, again: bool = False) -> Intent:
    """Run what is left of an intent. A second call runs nothing again. `again`: an earlier worker may have run part of it."""
    left = [i for i in range(len(intent.effects)) if i not in intent.done]
    for alike in _alike(intent.effects, left):
        effect = intent.effects[alike[0]]
        given = [{k: v for k, v in intent.effects[i].items() if k != "do"} for i in alike]
        if effect["do"] == "log":
            _logs(store, given)
        elif effect["do"] == "insert":
            _insert(store, effect["table"], rows=[r for g in given for r in (g.get("rows") or [g["row"]])])
        else:
            extra = {"again": True} if again and effect["do"] == "move" else {}
            intent.void = EFFECTS[effect["do"]](store, **given[0], **extra) is False
        if intent.void:
            break
        intent.done += alike
    if left:        # the effects are dropped once they have run: what they wrote is on record where it belongs
        store.update("intents", {"intent_id": intent.intent_id}, {"state": "done", "done": intent.done, "effects": [], "updated_at": util.iso()})
    return intent


def _alike(effects: list[dict], left: list[int]) -> list[list[int]]:
    """The effects that are left, in their order, with neighbours that add rows to one table put together: they go out as one statement."""
    out: list[list[int]] = []
    for i in left:
        one, before = effects[i], effects[out[-1][-1]] if out else {}
        if one["do"] in ("log", "insert") and one["do"] == before.get("do") and one.get("table") == before.get("table"):
            out[-1].append(i)
        else:
            out.append([i])
    return out


def run(store, kind: str, subject: str, target: str | None, effects: list[dict]) -> Intent:
    return apply(store, begin(store, kind, subject, target, effects))


def replay(store, subject: str | None = None, older_than_minutes: float = 0) -> int:
    """Finish the intents a stopped worker left behind, oldest first. Returns how many.

    Whoever holds a case calls it with the case before doing anything else. A sweep over everything passes an age,
    so that it leaves alone what another worker is in the middle of."""
    where: dict = {"state": "open"}
    if subject is not None:
        where["subject"] = subject
    if older_than_minutes:
        where["created_at"] = ("<", util.ago(minutes=older_than_minutes))
    rows = store.select("intents", where, order="created_at asc")
    failed = None
    for r in rows:
        try:
            apply(store, Intent(r["kind"], r["subject"], r["target_state"], r["effects"] or [], r["intent_id"]), again=True)
        except Exception as exc:
            if subject is not None:         # the case must not go on over a step that is still open
                raise
            failed = failed or exc          # a sweep: one that cannot be finished must not keep the others waiting
    if failed:
        raise failed
    return len(rows)
