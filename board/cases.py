"""Opening, joining and reopening cases on the board."""
from __future__ import annotations

from core import util
from core.log import activity, setting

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
            store.update("cases", {"case_id": c["case_id"]}, {"turn_ids": (c["turn_ids"] or []) + [turn["turn_id"]], "updated_at": util.iso()})
            activity(store, actor, "case.joined", c["case_id"], {"turn_id": turn["turn_id"], "trigger": trigger})
            return c["case_id"], "joined"
        fixes = [f for f in store.select("fixes", {"case_id": c["case_id"]}) if f["state"] in LIVE_FIX and f["handed_off_at"]]
        if fixes and min(f["handed_off_at"] for f in fixes) < turn["time"]:
            # The same pattern failed again after its fix: the closed case reopens.
            store.update("cases", {"case_id": c["case_id"]}, {
                "state": "investigate", "reopened": (c["reopened"] or 0) + 1, "closed_at": None,
                "turn_id": turn["turn_id"], "turn_ids": (c["turn_ids"] or []) + [turn["turn_id"]],
                "note": "reopened: the pattern failed again after its fix", "updated_at": util.iso()})
            activity(store, actor, "case.reopened", c["case_id"], {"turn_id": turn["turn_id"]})
            return c["case_id"], "reopened"
    from core import privacy
    question = privacy.redact(turn.get("question") or "")      # grouping reads and keeps redacted text only
    clustering = cfg is not None and cfg.flag("clustering") and not planted and bool(question)
    if clustering:
        from intake import cluster
        hit = cluster.find(store, cfg, question, turn.get("domain") or domain_of(turn.get("cited_assets")))
        if hit:
            c = store.get("cases", hit[0]["case_id"])
            if c and c["state"] not in TERMINAL and not c["planted"]:
                if turn["turn_id"] in (c["turn_ids"] or []):
                    return c["case_id"], "exists"
                store.update("cases", {"case_id": c["case_id"]}, {"turn_ids": (c["turn_ids"] or []) + [turn["turn_id"]], "updated_at": util.iso()})
                cluster.absorb(store, hit[0], cluster.vector(question, cfg, None, setting(store, "cluster.words", None)))
                activity(store, actor, "case.joined", c["case_id"], {"turn_id": turn["turn_id"], "trigger": trigger, "by": "similarity", "similarity": hit[1]})
                return c["case_id"], "joined"
    case_id = util.new_id("case")
    sig = signals or {}
    store.insert("cases", {
        "case_id": case_id, "trigger": trigger, "state": "open", "turn_id": turn["turn_id"],
        "turn_ids": [turn["turn_id"]], "pattern_key": key, "domain": turn.get("domain") or domain_of(turn.get("cited_assets")),
        "assets": turn.get("cited_assets") or [], "impact": sig.get("impact_tier", 0), "reach": 0,
        "priority": 1.0 + sig.get("impact_tier", 0), "planted": planted, "expected_verdict": expected,
        "reopened": 0, "related_cases": [c["case_id"] for c in same[:5]], "opened_at": util.iso(), "updated_at": util.iso(),
        "search": (question or "").lower()[:400]})        # redacted, lower case: what the case list searches
    if clustering:
        cluster.start(store, cfg, case_id, question, turn.get("domain") or domain_of(turn.get("cited_assets")))
    activity(store, actor, "case.opened", case_id, {"turn_id": turn["turn_id"], "trigger": trigger, "planted": planted})
    return case_id, "opened"


def domain_of(assets) -> str:
    for a in assets or []:
        parts = str(a).split(".")
        if len(parts) >= 2 and not parts[0].startswith("agent:"):
            return parts[-2]
    return "unknown"


def set_state(store, case_id: str, state: str, actor: str, **more) -> None:
    values = {"state": state, "updated_at": util.iso(), **more}
    if state in TERMINAL:
        store.update("clusters", {"case_id": case_id}, {"open": False, "updated_at": util.iso()})
    if state == "close":
        values.setdefault("closed_at", util.iso())
    store.update("cases", {"case_id": case_id}, values)
    activity(store, actor, "case.state", case_id, {"state": state})


def priority(cause: str | None, reach: int, impact: int, members: int = 1) -> float:
    """Cause, reach and impact together set a case's priority."""
    cause_weight = {"data_wrong": 1.3, "ai_wrong": 1.2, "org_disagrees": 1.1, "belief_wrong": 0.8, "unresolved": 1.0}.get(cause or "", 1.0)
    return round(cause_weight * (1 + impact) * (1 + min(reach, 20) / 5) * (1 + min(members - 1, 10) / 10), 2)
