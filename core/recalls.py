"""Recalls: wrong answers that nobody complained about and that already shaped work."""
from __future__ import annotations

import hashlib
from datetime import timedelta

from agents.steward import agent as steward
from core import approvals, benchmark, util
from core.log import activity
from core.platform import Asked, asked, stated


WITHDRAWN = "withdrawn"         # a recall nobody was told about, taken back with the verdict it rested on (core/approvals.py)


def _mark(key: str) -> str:
    """A short fingerprint of a question's key: enough to remember that it was checked, without the words."""
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def _unsound(cfg, platform, origin: dict, sick: dict) -> tuple:
    """From when until when answers built on this table were unsound. A late table was sound until it was late, a changed
    one until it changed. It was sound again when new rows arrived: a load that brought none, or a delete, mends nothing.
    A commit nobody can name may have brought them, so it ends the period too: what follows is not known to be unsound."""
    turn, hours, asset = util.parse_ts(origin["time"]), sick.get("age_hours"), sick.get("asset")
    since = turn if hours is None else turn - timedelta(hours=float(hours))
    if sick.get("check") == "freshness" and hours is not None:
        allowed = float((cfg.get("thresholds.expected_refresh_hours") or {}).get(asset, 24)) * cfg.threshold("freshness_grace", 1.5)
        since = min(turn, since + timedelta(hours=allowed))
    for e in platform.history(asset) or []:
        if e.at <= util.iso(turn) or e.operation not in ("data_load", "unknown") or (e.operation == "data_load" and e.rows == 0):
            continue
        h = platform.asset_health(asset, e.at)
        if e.operation == "unknown" or h.age_hours == 0 or (h.age_hours is None and h.fresh is None):
            return util.iso(since), e.at
    return util.iso(since), util.iso()


def sweep(store, cfg, platform, case: dict) -> list[dict]:
    """Find past answers in the failing region, recheck each, and register the recalls."""
    min_tier = int(cfg.threshold("recall_min_tier", 2))
    board = {f["claim"]: f["value"] for f in store.select("findings", {"case_id": case["case_id"]}, order="created_at asc")}
    members = set(case["turn_ids"] or [])
    mine = store.select("recalls", {"case_id": case["case_id"]})
    already = {r["turn_id"] for r in mine if r["state"] != WITHDRAWN}
    taken_back = {r["turn_id"] for r in mine} - already        # the verdict behind them was withdrawn. It is in force again, so they are looked at again
    candidates: list[tuple[dict, float | None, float | None]] = []
    reasons: dict[str, str] = {}        # why an answer is taken back when no corrected figure is known
    cost, checked = 0.0, []
    noticed = {(f.get("undo") or {}).get("recall_id") for f in store.select("fixes", {"case_id": case["case_id"], "type": "recall_notice"})}
    for r in store.select("recalls", {"case_id": case["case_id"], "state": "awaiting_signoff"}):
        if r["recall_id"] not in noticed:       # an earlier attempt died between the recall and its notice
            turn = store.get("turns", r["turn_id"]) or {}
            _notice(store, cfg, platform, case, r, turn.get("question") or "")

    if case["cause"] == "ai_wrong":
        keys = set((board.get("failure_region") or {}).get("failing_keys") or []) | {case["pattern_key"]}
        tol = cfg.threshold("judge_tolerance", 0.02)
        # What an earlier sweep of this case already rechecked is not paid for again: only questions new to the
        # region, and answers given since. An answer another case recalled with a corrected figure is settled too.
        earlier = store.select("activity_log", {"action": "recall.sweep", "subject": case["case_id"]}, order="time desc", limit=1)
        done, upto = set((earlier[0]["detail"] or {}).get("checked") or []) if earlier else set(), util.iso(util.parse_ts(earlier[0]["time"]) - timedelta(hours=6)) if earlier else ""
        settled = {r["turn_id"] for r in store.select("recalls", {"state": ("!=", WITHDRAWN)}, columns=["turn_id", "corrected_value"]) if r["corrected_value"] is not None}
        checked = sorted(done | {_mark(k) for k in keys})
        figures: dict = {}          # the same question asked on the same day has one certified figure, and is paid for once
        for key in sorted(keys):
            for turn in store.select("turns", {"pattern_key": key}):
                if turn["turn_id"] in members or turn["turn_id"] in already or turn["turn_id"] in settled or str(turn["turn_id"]).startswith("sentinel_"):
                    continue
                if _mark(key) in done and turn["time"] < upto and turn["turn_id"] not in taken_back:
                    continue
                if not any(c.isdigit() for c in turn["answer"] or ""):
                    continue
                # Recheck: a past answer may have been right when it was given.
                question = asked(store, platform, turn)
                answer = stated(cfg, question, turn["answer"])
                if answer is None:
                    continue
                same = (question.question, turn["time"][:10])
                if same not in figures:
                    figures[same] = platform.verify(question.question, turn["time"], question)
                    cost += figures[same].cost
                v = figures[same]
                if v.value is not None and benchmark.same_request(question, v) and not util.same_number(v.value, answer, tol):
                    candidates.append((turn, answer, v.value))
    elif case["cause"] == "data_wrong":
        origin = store.get("turns", case["turn_id"]) or {}
        taken = members | already
        for sick in [f["value"] for f in store.select("findings", {"case_id": case["case_id"], "claim": "source_unhealthy"}, order="created_at asc")] if origin else []:
            if sick.get("material") == "no":
                continue                # shown not to have moved the figure
            tables = {sick.get("asset"), sick.get("cited")} - {None, ""}
            since, until = _unsound(cfg, platform, origin, sick)
            for turn in store.select("turns", {"time": (">=", since)}):
                if turn["time"] < until and tables & set(turn["cited_assets"] or []) and turn["turn_id"] not in taken and not str(turn["turn_id"]).startswith("sentinel_"):
                    if sick.get("check") == "freshness" and platform.asset_health(sick.get("asset"), turn["time"]).fresh is True:
                        continue        # a history that starts after the case does not show every load
                    taken.add(turn["turn_id"])
                    reasons[turn["turn_id"]] = "source_was_stale" if sick.get("check") == "freshness" else "unknown"
                    candidates.append((turn, stated(cfg, Asked(turn["question"] or ""), turn["answer"]), None))       # of every answer on that table: not worth a call each

    signals = {s["turn_id"]: s for s in store.select("signals", {"turn_id": ("in", [c[0]["turn_id"] for c in candidates])})}
    # One wrong answer gets one recall, whichever case finds it first: nobody is told twice. A later case adds a
    # second only when it brings a corrected figure that the earlier recall did not have.
    told: dict[str, list] = {}
    for r in store.select("recalls", {"turn_id": ("in", [c[0]["turn_id"] for c in candidates]), "state": ("!=", WITHDRAWN)}, columns=["turn_id", "corrected_value"]) if candidates else []:
        told.setdefault(r["turn_id"], []).append(r["corrected_value"])
    out = []
    for turn, wrong, corrected in candidates:
        if turn["turn_id"] in told and (corrected is None or any(util.same_number(x, corrected, cfg.threshold("judge_tolerance", 0.02)) for x in told[turn["turn_id"]] if x is not None)):
            continue
        sig = signals.get(turn["turn_id"]) or {}
        if sig.get("thumb") == "down":
            continue   # that person already told us
        tier = int(sig.get("impact_tier") or 0)
        recall = {"recall_id": util.new_id("rcl"), "case_id": case["case_id"], "turn_id": turn["turn_id"], "person_hash": turn["person_hash"],
                  "impact_tier": tier, "state": "awaiting_signoff" if tier >= min_tier else "corrected", "wrong_value": wrong,
                  "corrected_value": corrected, "reason": "corrected" if corrected is not None else reasons.get(turn["turn_id"], "unknown"), "created_at": util.iso()}
        store.insert("recalls", recall)
        if tier >= min_tier:
            # A notice names the answer, what was wrong and the corrected figure. It waits for an owner's sign-off.
            _notice(store, cfg, platform, case, recall, turn["question"])
        out.append(recall)
    activity(store, "tracer", "recall.sweep", case["case_id"],
             {"found": len(out), "to_notify": sum(r["state"] == "awaiting_signoff" for r in out), "checked": checked}, cost)
    return out


def _notice(store, cfg, platform, case, recall, question) -> None:
    notice = steward.draft_recall_notice(store, case, recall, question)
    store.update("fixes", {"fix_id": notice["fix_id"]}, {"undo": {"recall_id": recall["recall_id"]}, "handoff_ref": None})
    approvals.submit(store, cfg, platform, notice["fix_id"])


def acknowledge(store, recall_id: str, person_hash: str) -> dict:
    recall = store.get("recalls", recall_id)
    if not recall or recall["person_hash"] != person_hash:
        raise ValueError("this recall is not addressed to you")
    if recall["state"] != "notified":
        raise ValueError("this recall has not been sent yet")
    store.update("recalls", {"recall_id": recall_id}, {"state": "acknowledged", "acknowledged_at": util.iso()})
    activity(store, "recall", "recall.acknowledged", recall_id, {})
    return store.get("recalls", recall_id)
