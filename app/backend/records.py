"""Whether the records can be trusted, as far as the app can know it: the hourly check that the tables agree, the seals over the
activity log, and the watches on what was sent.

The app holds no sealing key and may not hold one: whoever shows the log must not be the one who vouches for it. So it says
what is sealed and what is not, and what the last daily check found. It never says itself that a seal is right, and it does not
take a reported difference back: a click that marks an alert as read puts no line of the log right. Only an admin who writes
down how the difference came about settles it, and another difference opens it again (core/seal.py: standing).
"""
from __future__ import annotations

from core import reconcile, seal, util
from core.log import setting

LATE_HOURS = 3          # the seal job runs every hour. A row settles for an hour first
BROKEN = "audit_chain_broken"


def seals(store) -> dict:
    """{state: none | sealed | behind | broken | settled, seals, last, rows, not_sealed, oldest_not_sealed, alert, checked, open, settled, may_settle, sentence}. `open` is the check an
    admin would explain: its id goes back with their sentence, so that it covers what they had before them and nothing else."""
    rows = sorted(store.select("seals", {"table_name": "activity_log"}, columns=["last_id", "sealed_at", "row_count"]), key=lambda s: (s["last_id"] or "", s["sealed_at"] or ""))
    upto = str(rows[-1]["last_id"] or "").split(" ")[0] if rows else ""
    after = {"time": (">", upto)} if upto else {}
    alert = next(iter(store.select("alerts", {"kind": BROKEN}, order="time desc", limit=1)), None)
    left = store.count("activity_log", after)
    first = next(iter(store.select("activity_log", after or None, columns=["time"], order="time asc", limit=1)), None) if left else None
    late = bool(first and first["time"] and first["time"] < util.ago(hours=LATE_HOURS))
    now = seal.standing(store)
    last, open_, word = now["last"], now["open"], now["settled"]
    unexplained = open_ or alert and not (word and word["time"] >= (alert["time"] or ""))         # an alert from before checks were kept counts as open
    state = "broken" if unexplained else "settled" if last and not last["ok"] else "none" if not rows else "behind" if late else "sealed"
    mended = bool(open_ and last["ok"])
    return {"state": state, "seals": len(rows), "last": rows[-1]["sealed_at"] if rows else None, "rows": sum(s["row_count"] or 0 for s in rows), "not_sealed": left, "oldest_not_sealed": (first or {}).get("time"),
            "alert": alert and {"time": alert["time"], "message": alert["message"]}, "checked": last and {"time": last["at"], "ok": bool(last["ok"]), "differences": last["differences"]},
            "settled": word and {**{k: word[k] for k in ("time", "by", "differences")}, "note": (store.get("staff_notes", word["note"] or "") or {}).get("text")}, "may_settle": seal.may_settle(open_),
            "open": open_ and {"check_id": open_["check_id"], "time": open_["at"], "differences": open_["differences"], "earlier": now["earlier"]},
            "sentence": {"broken": ("An earlier check found that the log did not match its seals. The last one found no difference, and nobody has written down how it came about." if mended else
                                    "A full check found that the log does not match its seals. Look at the alert before anything else.") + " Marking it as read settles nothing: an admin has to write down how it came about."
                                   + (" That has to wait: the check could not read the log to its end, so nobody knows what else is in it. Put right the value it names, and run it again." if open_ and not seal.may_settle(open_) else ""),
                         "settled": "The log does not match its seals, and an admin has written down how that came about. The last check found the same and nothing else. Another difference raises the alert again.",
                         "none": "The seal job has not run here yet, so nothing would show a changed line.",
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
