"""Whether the records can be trusted, as far as the app can know it: the hourly check that the tables agree, the seals over the
activity log, and the watches on what was sent.

The app holds no sealing key and may not hold one: whoever shows the log must not be the one who vouches for it. So it says
what is sealed and what is not, and whether the daily check ever reported a difference. It never says itself that a seal is right,
and it does not take a reported difference back: a click that marks an alert as read puts no line of the log right.
"""
from __future__ import annotations

from core import reconcile, util
from core.log import setting

LATE_HOURS = 3          # the seal job runs every hour. A row settles for an hour first
BROKEN = "audit_chain_broken"


def seals(store) -> dict:
    """{state: none | sealed | behind | broken, seals, last, rows, not_sealed, oldest_not_sealed, alert, sentence}."""
    rows = sorted(store.select("seals", {"table_name": "activity_log"}, columns=["last_id", "sealed_at", "row_count"]), key=lambda s: (s["last_id"] or "", s["sealed_at"] or ""))
    upto = str(rows[-1]["last_id"] or "").split(" ")[0] if rows else ""
    after = {"time": (">", upto)} if upto else {}
    alert = next(iter(store.select("alerts", {"kind": BROKEN}, order="time desc", limit=1)), None)
    left = store.count("activity_log", after)
    first = next(iter(store.select("activity_log", after or None, columns=["time"], order="time asc", limit=1)), None) if left else None
    late = bool(first and first["time"] and first["time"] < util.ago(hours=LATE_HOURS))
    state = "broken" if alert else "none" if not rows else "behind" if late else "sealed"
    return {"state": state, "seals": len(rows), "last": rows[-1]["sealed_at"] if rows else None, "rows": sum(s["row_count"] or 0 for s in rows), "not_sealed": left, "oldest_not_sealed": (first or {}).get("time"),
            "alert": alert and {"time": alert["time"], "message": alert["message"]},
            "sentence": {"broken": "A full check found that the log does not match its seals. Look at the alert before anything else. Marking it as read settles nothing, and no record here says that it was settled.", "none": "The seal job has not run here yet, so nothing would show that a line was changed.",
                         "behind": "Part of the log has waited too long for a seal. Look whether the seal job runs.",
                         "sealed": "A changed line would show. A job of its own reads the whole log again every day and raises an alert when a line does not fit its seal."}[state]}


def watches(store) -> dict:
    """What was sent and is still being watched: {running, ended_not_read, next_ends, helped, did_not_help, sentence}."""
    now, rows = util.iso(), store.select("fixes", {"state": "watching"}, columns=["fix_id", "watch_until"])
    over = [r for r in rows if r["watch_until"] and r["watch_until"] < now]
    nearest = min((r["watch_until"] for r in rows if r["watch_until"] and r["watch_until"] >= now), default=None)
    done = [(f["watch_result"] or {}).get("helped") for f in store.select("fixes", {"state": ("in", ["confirmed", "reverted"])}, columns=["watch_result"])]
    return {"running": len(rows) - len(over), "ended_not_read": len(over), "next_ends": nearest, "helped": done.count(True), "did_not_help": done.count(False)}


def governed(store, seen=None) -> dict:
    """The three together, with the last result of the hourly check: {last_run, repaired, broken, overdue}. How many lines the log
    has is left out, and the watches are counted from what this person may see (`seen`): compared from one day to the next, either
    would tell what became of the one case of a small group."""
    last = setting(store, "reconcile.last", {}) or {}
    sealed = seals(store)
    shown = {**{k: v for k, v in sealed.items() if k not in ("rows", "not_sealed", "oldest_not_sealed")}, "newer_lines": sealed["not_sealed"] > 0}
    return {"reconciler": {"last_run": last.get("at"), "repaired": last.get("repaired") or {}, "broken": last.get("broken") or {}, "overdue": reconcile.overdue(store)}, "seals": shown, "watches": watches(seen or store)}
