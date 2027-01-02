"""Removing one person's records, by the hash Arbiter knows them by, and the legal hold that stops it.

Arbiter never stored who the person is: only the salted hash (`privacy.hash_person`). Every table that can hold their
words is named below, with what happens to it. A column added to the schema without a line here fails a test.

What stays, on purpose: the activity log, approvals and seals. They hold ids, digests and closed-list values and none
of the person's words, and removing rows from them would break the proof of who approved what.

    hold(store, cfg, by, on, reason, person_hash=None)    keep everything, for one person or for all
    erase(store, cfg, person_hash, by)                    remove; refused while a hold applies to them. A case that a hold on
                                                          somebody else covers is left whole, and the request stays open
    known(store, person_hash)                             how many questions and cases are on record for somebody
    run(store, cfg)                                       job `erasure`: carry out what two admins approved
"""
from __future__ import annotations

from core import privacy, util
from core.log import activity, change_setting, setting

GONE = "[erased]"
HOLD = "privacy.legal_hold"
# Tables whose rows are the person's own, by turn: removed.
BY_TURN = ("turns", "turns_redacted", "signals", "scores", "intake_shares")
# Tables about a case that quote or describe the question: removed for every case the person's turns are in.
BY_CASE = ("findings", "reruns", "deliberations", "messages", "beliefs", "clusters", "spans")
# Everything else that was looked at, and why nothing in it is removed here. Kept beside the code so a new table is a decision.
KEPT = {
    "activity_log": "ids, digests and closed values only; removing a row would break the seals",
    "approvals": "who decided, and the digest of the text; append-only",
    "seals": "digests", "audit_checks": "how many lines did not fit, and a digest of which", "guard_events": "closed values about agents", "asset_trust": "figures per table", "memory": "counts",
    "agent_health": "about agents", "proposals": "about rules", "work": "ids and error types", "work_runs": "ids and error types", "alerts": "fixed sentences and ids",
    "spend": "amounts", "eval_runs": "figures", "settings": "configuration", "intents": "ids", "breakers": "dependencies", "metrics": "figures", "migrations": "versions",
    "change_requests": "changes staff asked for; of a person only the hash, as the record that they were erased", "audit_samples": "ids", "assignments": "staff and ids", "delegations": "staff",
}
# Tables where a row stays and only the words in it go, or where rows go by another key: see `erase`.
CHANGED = ("cases", "verdicts", "fixes", "precedents", "recalls", "benchmark", "eval_set", "staff_notes")


class Held(ValueError):
    """A legal hold covers this person's records."""


def held(store, person_hash: str | None = None) -> str | None:
    """Why nothing may be removed, or None. A damaged value holds."""
    h = setting(store, HOLD)
    if h is None or h == {}:
        return None
    if not isinstance(h, dict) or h.get("all", False) is not False:
        return "a legal hold covers every record"
    people = h.get("people") or {}
    if not isinstance(people, dict):
        return "a legal hold covers every record"
    if person_hash is None:
        return "a legal hold covers some records" if people else None
    return "a legal hold covers this person's records" if person_hash in people else None


def on_hold(store) -> dict | None:
    """What the nightly retention must leave alone: None (nothing), {"all": True}, or the turns and cases of the people a hold names."""
    if held(store) is None:
        return None
    if held(store, "") is not None:         # nobody is called that: a hold that covers them covers everyone
        return {"all": True, "turns": [], "cases": []}
    people = sorted((setting(store, HOLD) or {}).get("people") or {})
    links = store.select("staff_notes", {"author": ("in", people), "note_id": ("like", privacy.ASKER + "%")}, columns=["subject", "digest"])
    turns = {x["digest"] for x in links} | {t["turn_id"] for table in ("turns", "turns_redacted") for t in store.select(table, {"person_hash": ("in", people)}, columns=["turn_id"])}
    within = _taken_in(store, turns)
    cases = {x["subject"] for x in links} | {c["case_id"] for c in within}
    turns |= {t for c in within for t in (c["turn_id"], *(c["turn_ids"] or [])) if t}           # what others asked in the same case is part of its record
    return {"all": False, "turns": sorted(turns), "cases": sorted(cases)}


def known(store, person_hash: str) -> dict:
    """How much is on record for one person: {"questions", "cases"}. Nobody can see from a hash that an address was mistyped; a
    count of nothing shows it. Read from tables the app may read."""
    links = privacy.asked_in(store, person_hash)
    turns = {t["turn_id"] for t in store.select("turns_redacted", {"person_hash": person_hash}, columns=["turn_id"])} | {x["digest"] for x in links}
    return {"questions": len(turns), "cases": len({x["subject"] for x in links} | {c["case_id"] for c in _taken_in(store, turns)})}


def _taken_in(store, turns: set) -> list[dict]:
    """The cases that one of these questions is in."""
    return [c for c in store.select("cases", columns=["case_id", "turn_id", "turn_ids", "pattern_key"]) if turns & {c["turn_id"], *(c["turn_ids"] or [])}] if turns else []


def _own_check(case: dict) -> bool:
    """A case Arbiter made itself from a benchmark question. Nobody asked it, so it is no reason to keep what somebody else said."""
    return str(case["turn_id"] or "").startswith(("sentinel_", "planted_"))


def expire_notes(store, cfg, held_back: dict | None) -> int:
    """Take the words out of old notes. What staff typed is the reason behind a decision, so it outlives the question by a
    time of its own (`privacy.staff_notes_days`), counted from the note, and never goes while its case is open. The row
    stays, because the log, the approvals and the verdicts name it. Rows that say who asked are no notes: only an erasure
    removes those, or the person could not be found again. What still stands keeps its words: a hold, and a ruling that
    decides later cases."""
    days = max(float(cfg.nonzero("privacy.staff_notes_days")), float(cfg.nonzero("privacy.retention_days")))
    old = [n for n in store.select("staff_notes", {"created_at": ("<", util.ago(days=days)), "erased": False}, columns=["note_id", "subject"]) if not n["note_id"].startswith((privacy.ASKER, privacy.FIRST))]
    if not old:
        return 0
    about = {f["fix_id"]: f["case_id"] for f in store.select("fixes", {"fix_id": ("in", sorted({n["subject"] for n in old if n["subject"]}))}, columns=["fix_id", "case_id"])}
    ids = sorted({about.get(n["subject"], n["subject"]) for n in old if n["subject"]})
    keep = {c["case_id"] for c in store.select("cases", {"case_id": ("in", ids)}, columns=["case_id", "state"]) if c["state"] not in ("learn", "close")} | set((held_back or {}).get("cases") or [])
    if held(store) is not None:
        keep.add(HOLD)
    standing = {p["decision"] for p in store.select("precedents", {"state": ("in", ["active", "proposed"])}, columns=["decision"])}
    go = [n["note_id"] for n in old if about.get(n["subject"], n["subject"]) not in keep and n["note_id"] not in standing]
    if go:
        store.update("staff_notes", {"note_id": ("in", go)}, {"text": None, "digest": None, "erased": True})
    return len(go)


def hold(store, cfg, by: str, on: bool, reason: str, person_hash: str | None = None) -> dict:
    """Place or lift a hold, for one person or for everyone. Anyone who may place one
    places it at once; the route lets only governance lift one, so that the admins who erase cannot."""
    if on is not True and on is not False:
        raise ValueError("this switch takes true or false and nothing else")
    privacy.reason_given(reason)
    note = privacy.staff_text(store, HOLD, by, reason)

    def put(old):
        old = dict(old or {})
        entry = {"by": by, "at": util.iso(), "reason": note}
        if person_hash is None:
            return {**old, "all": entry if on else False}
        people = {k: v for k, v in (old.get("people") or {}).items() if k != person_hash}
        return {**old, "people": {**people, **({person_hash: entry} if on else {})}}
    value = change_setting(store, HOLD, put, by)
    activity(store, by, "privacy.hold_on" if on else "privacy.hold_off", "", {"covers": "everyone" if person_hash is None else "one person", "reason": note})
    return value


def erase(store, cfg, person_hash: str, by: str) -> dict:
    """Remove what one person asked and everything written about it. Safe to run again after a stop: what is left is found again."""
    if not isinstance(person_hash, str) or not person_hash.startswith("p_"):
        raise ValueError("a person is named by the hash Arbiter keeps, which starts with p_")
    why = held(store, person_hash)
    if why:
        raise Held(why + ": lift it before anything is removed")
    turns = {t["turn_id"]: t for table in ("turns", "turns_redacted") for t in store.select(table, {"person_hash": person_hash}, columns=["turn_id", "question", "pattern_key"])}
    # Cases outlive turns, so an attempt that stopped half-way is finished from the list kept in the first step.
    left = setting(store, "privacy.erasing", {}) or {}
    # Where retention has removed the question already, what the case remembered of who asked leads to it.
    links = privacy.asked_in(store, person_hash)
    mine = set(turns) | {x["digest"] for x in links} | set((left.get(person_hash) or {}).get("turns") or [])
    touched = _taken_in(store, mine)
    # A hold on somebody else covers the whole case they are in, with this person's question in it. Such a case is left as it is.
    hold_on = on_hold(store) or {"turns": [], "cases": []}
    covered = set(hold_on["cases"])
    wait = [c for c in touched if c["case_id"] in covered]
    if wait:
        touched = [c for c in touched if c["case_id"] not in covered]
        mine -= set(hold_on["turns"]) | {x["digest"] for x in links if x["subject"] in covered}
        turns, links = {t: row for t, row in turns.items() if t in mine}, [x for x in links if x["digest"] in mine]
    waiting = sorted(c["case_id"] for c in wait)
    # A case is written about one question at a time: the one that opened it, or reopened it. Where that was this person's,
    # everything written goes. Where they only joined somebody else's case, their question leaves it and the case stays.
    wrote = {a["subject"] for a in store.select("activity_log", {"action": ("in", ["case.opened", "case.reopened"]), "subject": ("in", [c["case_id"] for c in touched])})
             if (a["detail"] or {}).get("turn_id") in mine} if touched else set()
    cases = [c for c in touched if c["case_id"] in wrote or c["turn_id"] in mine or not set(c["turn_ids"] or []) - mine]
    for c in touched:
        store.update("cases", {"case_id": c["case_id"]}, {"turn_ids": [t for t in c["turn_ids"] or [] if t not in mine]})
    ids = [c["case_id"] for c in cases]
    keys = {k for k in [t["pattern_key"] for t in turns.values()] + [c["pattern_key"] for c in cases] + list((left.get(person_hash) or {}).get("keys") or []) if k}
    keys -= {c["pattern_key"] for c in wait}
    gone = {x["text"] for x in links if x["text"] and x["digest"] not in turns}
    if gone:
        keys |= {r["pattern_key"] for table in ("precedents", "benchmark", "cases") for r in store.select(table, columns=["pattern_key"]) if r["pattern_key"] and privacy.key_tag(r["pattern_key"]) in gone}
    # Somebody else asked the same question: what was settled about it is not this person's. A test Arbiter planted on a question is nobody else.
    alike = store.select("cases", {"pattern_key": ("in", sorted(keys))}, columns=["case_id", "turn_id", "pattern_key"]) if keys else []
    shared = {c["pattern_key"] for c in alike if c["case_id"] not in ids and not _own_check(c)}
    tests = [c for c in alike if c["case_id"] not in ids and _own_check(c) and c["pattern_key"] not in shared]
    ids += [c["case_id"] for c in tests]
    removed: dict[str, int] = {}
    if mine:
        change_setting(store, "privacy.erasing", lambda old: {**(old or {}), person_hash: {"turns": sorted(mine), "keys": sorted(keys)}}, by)

    def drop(table, where):
        n = store.count(table, where)
        if n:
            store.delete(table, where)
            removed[table] = removed.get(table, 0) + n

    def blank(table, where, values):
        n = store.count(table, where)
        if n:
            store.update(table, where, values)
            removed[table] = removed.get(table, 0) + n
    for table in BY_TURN if tests else ():          # the test was asked in this person's words
        drop(table, {"turn_id": ("in", [c["turn_id"] for c in tests])})
    if ids:
        about = {"case_id": ("in", ids)}
        fixes = [f["fix_id"] for f in store.select("fixes", about, columns=["fix_id"])]
        for table in BY_CASE:
            drop(table, about)
        blank("fixes", {**about, "state": ("in", ["drafted", "proving", "awaiting_approval", "held", "approved"])}, {"state": "rejected", "reason": "withdrawn: the person's records were erased"})
        blank("fixes", about, {"draft": GONE, "title": GONE, "target": GONE, "patch": None, "proof": None, "undo": None})
        blank("cases", about, {"search": None, "pattern_key": None, "note": None})
        blank("verdicts", about, {"support": None, "contributing": None})
        drop("eval_set", about)
        notes = [n["note_id"] for n in store.select("staff_notes", {"subject": ("in", ids + fixes)}, columns=["note_id"]) if not n["note_id"].startswith((privacy.ASKER, privacy.FIRST))]
        if notes:
            blank("staff_notes", {"note_id": ("in", notes)}, {"text": None, "digest": None, "erased": True})
    keys -= shared
    if keys:
        store.update_setting("memory.patterns", lambda old: [{**g, "signatures": [k for k in g.get("signatures") or [] if k not in keys]} for g in old or []], by)
        for table in ("precedents", "benchmark"):
            drop(table, {"pattern_key": ("in", sorted(keys))})
    words = [set(util.tokens(privacy.stored_question(store, t))) for t in turns.values()]
    if words and setting(store, "cluster.words"):
        store.update_setting("cluster.words", lambda old: _uncount(old or {}, words), by)
    told = [r["recall_id"] for r in store.select("recalls", {"person_hash": person_hash}, columns=["recall_id", "case_id"]) if r["case_id"] not in covered]
    if told:
        drop("recalls", {"recall_id": ("in", told)})
    drop("staff_notes", {"author": person_hash, "note_id": ("like", privacy.FIRST + "%")})         # they are not counted as somebody who asked any more
    store.__dict__.pop("_reached_floor", None)
    if mine:
        drop("recalls", {"turn_id": ("in", sorted(mine))})
        for table in BY_TURN:
            drop(table, {"turn_id": ("in", sorted(mine))})
        drop("staff_notes", {"author": person_hash, "note_id": ("like", privacy.ASKER + "%"), "digest": ("in", sorted(mine))})      # last: what leads to the cases
        change_setting(store, "privacy.erasing", lambda old: {k: v for k, v in (old or {}).items() if k != person_hash}, by)
    cases_gone = len(ids) - len(tests)
    activity(store, by, "privacy.erased", "", {"turns": len(mine), "cases": cases_gone, "removed": removed, **({"waiting_for_a_hold": waiting} if waiting else {})})
    return {"state": "waits" if waiting else "erased", "turns": len(mine), "cases": cases_gone, "removed": removed, "waiting_for_a_hold": waiting, "cases_nobody_can_place": _unplaced(store),
            "left": "Source tables are read-only to Arbiter: a record that is still in the trace table can be read in again. Remove it there first."}


def _unplaced(store) -> int:
    """Cases that say nothing about who asked: their question is past retention, and they were opened before cases kept
    whose it was. One of them may be this person's, and nothing here can tell."""
    known = {x["subject"] for x in store.select("staff_notes", {"note_id": ("like", privacy.ASKER + "%")}, columns=["subject"])} | {None}
    turns = {t["turn_id"] for t in store.select("turns_redacted", columns=["turn_id"])}
    return sum(1 for c in store.select("cases", columns=["case_id", "turn_id", "pattern_key"])
               if c["pattern_key"] and c["case_id"] not in known and c["turn_id"] not in turns and not _own_check(c))


def _uncount(counts: dict, questions: list[set]) -> dict:
    """The word counts that grouping uses, without this person's questions. A word nobody else used goes."""
    out = {k: v for k, v in counts.items()}
    for words in questions:
        for w in words:
            if isinstance(out.get(w), list):
                out[w] = [out[w][0] - 1, *out[w][1:]]
    return {k: v for k, v in out.items() if k.startswith("_") or not isinstance(v, list) or v[0] > 0}


def approved(store, cfg, person_hash: str, by: str) -> dict:
    """Two admins agreed. The app may not read or remove raw questions in a workspace, so there the job does it. Returns what
    was done, or that it will be."""
    why = held(store, person_hash)
    if why:
        raise Held(why + ": lift it before anything is removed")
    change_setting(store, "privacy.to_erase", lambda old: sorted(set(old or []) | {person_hash}), by)
    return run(store, cfg, by, person_hash) if cfg.sim else {"state": "queued", "questions": None, "cases": None, "waiting_for_a_hold": []}


def run(store, cfg, by: str = "erasure", only: str | None = None) -> dict:
    """Carry out the approved erasures. One that a hold covers waits, and so does what is left of one where a hold on somebody
    else covers a case they share. With `only`, one person's, and the answer says what was done for them."""
    done, waiting = 0, 0
    for person_hash in [p for p in setting(store, "privacy.to_erase", []) or [] if only in (None, p)]:
        try:
            out = erase(store, cfg, person_hash, by)
        except Held:
            waiting += 1
            continue
        if out["waiting_for_a_hold"]:
            waiting += 1
        else:
            done += 1
            change_setting(store, "privacy.to_erase", lambda old, p=person_hash: [x for x in old or [] if x != p], by)
        if only:
            return {"state": out["state"], "questions": out["turns"], "cases": out["cases"], "waiting_for_a_hold": out["waiting_for_a_hold"],
                    **({"cases_nobody_can_place": out["cases_nobody_can_place"]} if out["cases_nobody_can_place"] else {})}
    return {"erased": done, "waiting_for_a_hold": waiting}
