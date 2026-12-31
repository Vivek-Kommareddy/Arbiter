"""Opening, joining and reopening cases on the board.

Every change here touches several rows, so each is written down first and then carried out (core/intents.py). A change
cut short is finished by whoever comes next: a case never moves without its log entry, and never the other way round.
Where somebody else moved the case first, the whole change is dropped: no entry, and nothing that follows from it.
"""
from __future__ import annotations

import hashlib
import threading
from datetime import timedelta

from core import intents, util
from core.log import setting

TERMINAL = ("close", "learn")
LIVE_FIX = ("handed_off", "watching", "confirmed")


def open_case(store, turn: dict, trigger: str, signals: dict | None = None, planted: bool = False,
              expected: str | None = None, actor: str = "intake", cfg=None) -> tuple[str, str]:
    """Open a case for a turn, or attach the turn to the case that already covers it.

    Returns (case_id, what happened): opened | joined | reopened | exists.
    """
    key = turn.get("pattern_key") or ""
    same = store.select("cases", {"pattern_key": key}, order="opened_at desc") if key and not planted else []
    for c in same:
        if turn["turn_id"] in (c["turn_ids"] or []):
            return c["case_id"], "exists"
    for c in same:
        if c["planted"]:
            continue
        if c["state"] not in TERMINAL:
            join(store, c["case_id"], turn["turn_id"], actor, {"trigger": trigger})
            return c["case_id"], "joined"
        fixes = [f for f in store.select("fixes", {"case_id": c["case_id"]}) if f["state"] in LIVE_FIX and f["handed_off_at"]]
        if fixes and min(f["handed_off_at"] for f in fixes) < turn["time"]:
            # The same pattern failed again after its fix: the closed case reopens.
            reopen(store, c, "the pattern failed again after its fix", actor, {"turn_id": turn["turn_id"]}, turn_id=turn["turn_id"])
            return c["case_id"], "reopened"
    from core import privacy
    # Grouping reads and keeps redacted text only: the text intake stored, where it gave one (it may have been
    # through the second pass, or withheld), and never the raw question when that exists.
    question = privacy.stored_question(store, turn)
    if question == privacy.WITHHELD:
        question = ""
    # A question about one named person, record or thing ("claims for [NAME]") joins only its exact twin. What
    # was removed is not there to compare, so similarity would put two different people in one case.
    specific = " zq" in f" {key}" or bool(privacy._LABEL.search(question))
    clustering = cfg is not None and cfg.flag("clustering") and not planted and bool(question) and not specific
    if clustering:
        from intake import cluster
        hit = cluster.find(store, cfg, question, turn.get("domain") or domain_of(turn.get("cited_assets")))
        if hit:
            c = store.get("cases", hit[0]["case_id"])
            if c and c["state"] not in TERMINAL and not c["planted"]:
                if turn["turn_id"] in (c["turn_ids"] or []):
                    return c["case_id"], "exists"
                join(store, c["case_id"], turn["turn_id"], actor, {"trigger": trigger, "by": "similarity", "similarity": hit[1]})
                cluster.absorb(store, hit[0], cluster.vector(question, cfg, None, setting(store, "cluster.words", None)))
                return c["case_id"], "joined"
    case_id = "case_" + hashlib.sha256(f"{turn['turn_id']}|{planted}".encode()).hexdigest()[:12]      # opened again after a failure, it is the same case
    sig = signals or {}
    row = {
        "case_id": case_id, "trigger": trigger, "state": "open", "turn_id": turn["turn_id"],
        "turn_ids": [turn["turn_id"]], "pattern_key": key, "domain": turn.get("domain") or domain_of(turn.get("cited_assets")),
        "assets": turn.get("cited_assets") or [], "impact": sig.get("impact_tier", 0), "reach": 0,
        "priority": 1.0 + sig.get("impact_tier", 0), "planted": planted, "expected_verdict": expected,
        "reopened": 0, "related_cases": [c["case_id"] for c in same[:5]], "opened_at": util.iso(), "updated_at": util.iso(),
        "search": (question or "").lower()[:400]}         # redacted, lower case: what the case list searches
    intents.run(store, "case.open", case_id, "open", [{"do": "insert", "table": "cases", "row": row},
                                                      intents.log(actor, "case.opened", case_id, {"turn_id": turn["turn_id"], "trigger": trigger, "planted": planted}, once="opened")])
    if clustering:
        cluster.start(store, cfg, case_id, question, row["domain"])
    return case_id, "opened"


def _join(store, case_id: str, turn_id: str) -> None:
    """The effect that adds a turn to a case. Two writers adding at once both land."""
    for _ in range(8):
        c = store.get("cases", case_id)
        if c is None or turn_id in (c["turn_ids"] or []):
            return
        store.update("cases", {"case_id": case_id, "updated_at": c["updated_at"]}, {"turn_ids": (c["turn_ids"] or []) + [turn_id], "updated_at": _later(c["updated_at"])})


intents.EFFECTS["join"] = _join


def _later(before: str | None) -> str:
    """Now, and never the same instant as before: the time of the last change is how a case's versions are told apart."""
    now = util.iso()
    return now if now != before else util.iso(util.parse_ts(now) + timedelta(milliseconds=1))


def join(store, case_id: str, turn_id: str, actor: str, detail: dict) -> None:
    intents.run(store, "case.join", case_id, None, [{"do": "join", "case_id": case_id, "turn_id": turn_id},
                                                    intents.log(actor, "case.joined", case_id, {"turn_id": turn_id, **detail}, once=turn_id)])


def _cluster(case_id: str, open: bool) -> dict:
    return {"do": "update", "table": "clusters", "where": {"case_id": case_id}, "values": {"open": open, "updated_at": util.iso()}}


def reopen(store, case: dict, why: str, actor: str, detail: dict | None = None, turn_id: str | None = None, by_fix: str | None = None) -> None:
    """Investigate a closed case again, because what was sent before did not hold.

    `reopened_at` is written in the same statement as the state: everything drafted before it is history."""
    if intents.replay(store, case["case_id"]):      # closing it was cut short: that is finished before it is undone
        case = store.get("cases", case["case_id"])
    at = _later(case["updated_at"])
    values = {"state": "investigate", "reopened": (case["reopened"] or 0) + 1, "reopened_at": at, "reopened_by_fix": by_fix, "closed_at": None,
              "note": f"reopened: {why}", "updated_at": at}
    if turn_id:
        values |= {"turn_id": turn_id, "turn_ids": (case["turn_ids"] or []) + [turn_id]}
    intents.run(store, "case.reopen", case["case_id"], "investigate",
                [{"do": "move", "table": "cases", "where": {"case_id": case["case_id"], "state": case["state"]}, "values": values},
                 _cluster(case["case_id"], True),
                 intents.log(actor, "case.reopened", case["case_id"], detail, once=str(values["reopened"]))])


def domain_of(assets) -> str:
    for a in assets or []:
        parts = str(a).split(".")
        if len(parts) >= 2 and not parts[0].startswith("agent:"):
            return parts[-2]
    return "unknown"


_wrote = threading.local()


def last_written(case_id: str) -> str | None:
    """The version (`state@updated_at`) this thread last gave the case with set_state, if it has since the last clear."""
    return getattr(_wrote, "versions", {}).get(case_id)


def clear_written(case_id: str) -> None:
    getattr(_wrote, "versions", {}).pop(case_id, None)


def _question(store, case: dict) -> str:
    from core import privacy
    text = privacy.stored_question(store, store.get("turns", case["turn_id"]) or {"turn_id": case["turn_id"], "question": ""}) or ""
    return "" if text == privacy.WITHHELD or " zq" in f" {case['pattern_key']}" or privacy._LABEL.search(text) else text


def wants_cluster(store, case: dict) -> bool:
    """Whether similar complaints should be able to join this case (never one about a single named person or record)."""
    return not case["planted"] and bool(_question(store, case))


def start_cluster(store, cfg, case: dict) -> None:
    """Give an open case the cluster that opening it was cut short of."""
    from intake import cluster
    if not store.count("clusters", {"case_id": case["case_id"]}):
        cluster.start(store, cfg, case["case_id"], _question(store, case), case["domain"])


def set_state(store, case_id: str, state: str, actor: str, *, was: str | None = None, before: list | None = None, after: list | None = None, **more) -> bool:
    """Move a case and say so in the log, as one step. `before` and `after` are further effects that belong to it.

    `was` is the state the caller found the case in. When somebody has moved the case on since, nothing is written but
    what is in `before`, and the answer is False. Without `was` the case is moved from wherever it is."""
    said, anywhere = False, was is None
    for _ in range(4 if anywhere else 1):
        if anywhere:
            finished = intents.replay(store, case_id)       # a step of this case that was cut short is finished before a new one starts
            was = (store.get("cases", case_id) or {}).get("state")
            said = bool(finished) and was == state          # it was this very move, asked for again after an error: one entry is enough
        values = {"state": state, "updated_at": util.iso(), **more}
        if state == "close":
            values.setdefault("closed_at", util.iso())
        effects = list(before or []) + [{"do": "move", "table": "cases", "where": {"case_id": case_id, "state": was}, "values": values}]
        if state in TERMINAL or was in TERMINAL:         # a closed case is not joined by similar complaints, one that is open again is
            effects.append(_cluster(case_id, state not in TERMINAL))
        if not intents.run(store, "case.move", case_id, state, effects + ([] if said else [intents.log(actor, "case.state", case_id, {"state": state})]) + list(after or [])).void:
            if not hasattr(_wrote, "versions"):
                _wrote.versions = {}
            _wrote.versions[case_id] = f"{state}@{values['updated_at']}"
            return True
    return False


def priority(cause: str | None, reach: int, impact: int, members: int = 1) -> float:
    """Cause, reach and impact together set a case's priority."""
    cause_weight = {"data_wrong": 1.3, "ai_wrong": 1.2, "org_disagrees": 1.1, "belief_wrong": 0.8, "unresolved": 1.0}.get(cause or "", 1.0)
    return round(cause_weight * (1 + impact) * (1 + min(reach, 20) / 5) * (1 + min(members - 1, 10) / 10), 2)
