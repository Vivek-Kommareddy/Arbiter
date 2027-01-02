"""Copies of Arbiter's own tables, and the way back.

`backup` copies every table as it was at one moment, beside the table itself, so whoever may not read a table may not
read its copy. The last thing written is a line in the copy itself that says it is complete, so a copy can be found and
put back when the log is gone, and one that was cut short is never offered and is removed by the next run.

`restore` puts a copy back and leaves Arbiter in recovery mode: the stop switch is on, so nothing is investigated or sent
until an admin has looked and releases it. After a restore the tables are older than the world, and older than what
people have decided since. So:

* the append-only tables only gain rows. The log still knows every send made since the copy: such a fix is marked as
  sent. It knows every rollback too: such a fix stays rolled back, and its case goes to a reviewer;
* an approved or half-sent fix the log cannot account for becomes `check_at_target`: a person looks, and settles it from the approval desk;
* where the log itself was lost, every draft still waiting says that it may have been sent already;
* what people have set since stays: roles, delegations, thresholds, approval modes, a legal hold, a suspended agent. A
  switch is on afterwards only if it was on both in the copy and just before the restore, and auto mode is off;
* the intake checkpoints go back to the time of the copy, so every complaint since is read again.

This protects against a bad deletion or a bad release. It does not protect against losing the schema or the catalog
itself: the copies sit there too. UNTESTED in a workspace.
"""
from __future__ import annotations

import re
from datetime import timedelta

from board import cases
from board.schema import SCHEMA_VERSION, TABLES
from core import approvals, breaker, controls, queue, util
from core.config import effective
from core.log import activity
from core.platform import TRANSIENT

ACTOR = "backup"
KEEP = 7                                    # copies kept; the job runs once a day
UNFINISHED_HOURS = 6                        # a copy without its last line is given up after this long
COMPLETE = "backup.complete"                # that line: a row in the copy of `settings`, never in the table
SKIPPED = ("spans", "metrics")              # measurements of the running system: they say nothing about any case
AS_NOW = ("agent_health", "delegations")    # who may work or decide: only rows that are missing come from the copy
PENDING = ("approved", "sending", "failed")
MAYBE_SENT = "A backup was put back and the log since then is missing or has a gap: this may already have been sent. Look at the target before approving it."


class RestoreError(ValueError):
    pass


def tables() -> list[str]:
    return [t for t in TABLES if t not in SKIPPED]


def _made(copy_id: str) -> str | None:
    """When a copy was started, from its id. None: this module did not make it."""
    m = re.fullmatch(r"b(\d{4})(\d\d)(\d\d)(\d\d)(\d\d)(\d\d)[0-9a-f]{4}", copy_id)
    return "{}-{}-{}T{}:{}:{}Z".format(*m.groups()) if m else None


def _look(store) -> tuple[list[dict], list[str]]:
    """(the complete copies, newest first; the ids of those that never got that far)."""
    whole, parts = [], []
    for copy_id, held in store.copies().items():
        last = next((r for r in store.copy_rows(copy_id, "settings") if r["key"] == COMPLETE), None) if "settings" in held else None
        if last and set(last["value"]["rows"]) <= set(held):
            whole.append({"backup_id": copy_id, "at": last["updated_at"], **last["value"]})
        elif _made(copy_id):
            parts.append(copy_id)
    return sorted(whole, key=lambda b: b["at"], reverse=True), parts


def listing(store) -> list[dict]:
    """The copies that can be put back, newest first."""
    return _look(store)[0]


def _drop(store, copy_id: str) -> None:
    held = store.copies().get(copy_id, [])
    store.copy_drop(copy_id, sorted(held, key=lambda t: t != "settings"))      # first the table that calls it complete


def clear(store, cfg) -> int:
    """Remove the copies that are not needed any more: a copy holds question text. Also those that were cut short.
    The newest one is kept past a week, in case backups have stopped, but never past the retention period."""
    whole, parts = _look(store)
    days = float(cfg.get("privacy.retention_days", 90) or 90)
    week, late = util.ago(days=min(KEEP, days)), util.ago(days=days)
    old = [b["backup_id"] for n, b in enumerate(whole) if n >= KEEP or b["at"] < (week if n else late)]
    dead = [c for c in parts if _made(c) < util.ago(hours=UNFINISHED_HOURS)]
    for copy_id in old + dead:
        _drop(store, copy_id)
        activity(store, ACTOR, "backup.removed", copy_id, {"complete": copy_id in old})
    return len(old) + len(dead)


def backup(store, cfg) -> dict:
    """Copy every table, then remove the copies that are too old. A copy that did not finish is never offered."""
    removed = clear(store, cfg)             # first: should this run fail as well, what the last one left is gone
    copy_id, started = "b" + util.now().strftime("%Y%m%d%H%M%S") + util.new_id("x")[-4:], util.iso()
    names = tables()
    try:
        store.copy_out(copy_id, names)
        rows = {t: store.copy_count(copy_id, t) for t in names}
        store.copy_add(copy_id, "settings", {"key": COMPLETE, "value": {"started": started, "schema_version": SCHEMA_VERSION, "rows": rows}, "updated_by": ACTOR, "updated_at": util.iso(), "version": 1})
    except Exception:
        try:
            _drop(store, copy_id)
        except Exception:                   # the store is away: the next run finds it
            pass
        raise
    activity(store, ACTOR, "backup.made", copy_id, {"started": started, "schema_version": SCHEMA_VERSION, "rows": rows})
    return {"backup_id": copy_id, "tables": len(names), "rows": sum(rows.values()), "removed": removed + clear(store, cfg)}


def restore(store, cfg, backup_id: str, by: str = "recovery") -> dict:
    """Put one copy back, in recovery mode. Safe to run again if it was cut short: every step gives the same result.

    `cfg` is the configuration as it was deployed: a switch nobody has set counts as it stands there."""
    chosen = next((b for b in listing(store) if b["backup_id"] == backup_id), None)
    if chosen is None:
        raise RestoreError("there is no complete backup with that id")
    made = chosen.get("started") or chosen["at"]
    stop = "A backup is being put back. Nothing runs or leaves until an admin has checked the recovery and releases this."
    try:
        controls.set_stop(store, True, by, stop)
    except TRANSIENT:
        raise
    except Exception:                       # the table of settings, or the log, was dropped
        store.ensure_schema()
        controls.set_stop(store, True, by, stop)
    store.ensure_schema()                   # any other table that was dropped is made again before it is filled
    log_kept = bool(store.count("activity_log", {"action": "backup.made", "subject": backup_id}))      # written right after the copy, so never in it
    known = [t for t in tables() if t in (chosen.get("rows") or {})]
    for t in known:
        if t in AS_NOW:
            store.insert_absent(t, store.copy_rows(backup_id, t))
        elif t != "settings":
            store.copy_back(backup_id, t)
    changed = _settings(store, cfg, backup_id, made, by)
    import migrations
    migrated = migrations.run(store)

    leased = store.count("work", {"state": "leased"})
    if leased:
        store.update("work", {"state": "leased"}, {"state": "queued", "lease_owner": None, "lease_until": None, "attempts": 0, "updated_at": util.iso()})
    breaker.reset(store, by)
    queue.release_ready(store)
    sends = _settle_sends(store, effective(cfg, store), made, by, log_kept)
    out = {"backup_id": backup_id, "made_at": made, "at": util.iso(), "by": by, "migrated": migrated, **changed, **sends,
           "erased_since": store.count("activity_log", {"action": "privacy.erased", "time": (">=", made)})}
    store.update_setting("recovery", lambda _: {"on": True, **out}, by)
    activity(store, by, "backup.restored", backup_id, out)
    return out


def _settings(store, cfg, backup_id: str, made: str, by: str) -> dict:
    """What people have set since the copy stays. Back go the intake checkpoints, and settings that are gone."""
    now = {r["key"]: r["value"] for r in store.select("settings")}
    then = {r["key"]: r["value"] for r in store.copy_rows(backup_id, "settings") if r["key"] != COMPLETE}
    write = {k: v for k, v in then.items() if k not in now}
    for key in {k for k in {**now, **then} if k.startswith("intake.watermark.")}:
        if key in then:
            write[key] = min(x for x in (then[key], now.get(key), made) if x) if then[key] else None
        else:                               # a source attached since: read from its beginning again
            store.delete("settings", {"key": key})

    def on(flags, name) -> bool:
        return (flags or {}).get(name, cfg.get(f"features.{name}")) is True
    a, b = now.get("features") or {}, then.get("features") or {}
    flags = {k: on(a, k) and on(b, k) and k != "auto_mode" for k in {*a, *b, *(["auto_mode"] if cfg.flag("auto_mode") else [])}}
    if flags:
        write["features"] = flags
    write = {k: v for k, v in write.items() if k not in now or now[k] != v}
    for key, value in sorted(write.items()):
        store.update_setting(key, lambda _, value=value: value, by)
    return {"settings_put_back": sorted(k for k in write if k != "features" and not k.startswith(("intake.", "health.", "reconcile."))),
            "switched_off": sorted(k for k, v in flags.items() if not v and (on(a, k) or on(b, k)))}


def _settle_sends(store, cfg, made: str, by: str, log_kept: bool) -> dict:
    """What has left since the copy is marked as sent, what was undone since stays undone, and what may have left is a question for a person."""
    said: dict[str, dict] = {"sent": {}, "undone": {}}
    for a in store.select("activity_log", {"action": ("in", ["fix.sent", "fix.handed_off", "fix.rolled_back", "fix.undone_by_hand"]), "time": (">=", util.iso(util.parse_ts(made) - timedelta(minutes=30)))}, order="time asc"):
        held = said["sent" if a["action"] in ("fix.sent", "fix.handed_off") else "undone"]
        held[a["subject"]] = {**held.get(a["subject"], {}), **{k: v for k, v in (a["detail"] or {}).items() if k in ("ref", "undo", "undone_at_target")}, "time": a["time"],
                               **({"by_hand": {"by": a["actor"], "at": a["time"], "reason": (a["detail"] or {}).get("reason")}} if a["action"] == "fix.undone_by_hand" else {})}
    sent, undone = said["sent"], said["undone"]
    fixes = {f["fix_id"]: f for f in store.select("fixes", {"fix_id": ("in", sorted({*sent, *undone}))}, columns=["fix_id", "case_id", "state", "type", "undo", "handoff_ref", "handed_off_at"])} if sent or undone else {}
    late, back = [], []
    for fix_id, f in fixes.items():
        s, u = sent.get(fix_id), undone.get(fix_id)
        gone = {k: u[k] for k in ("undone_at_target", "by_hand") if k in u} if u else {}
        if f["state"] == "reverted" and gone.get("by_hand"):        # rolled back before the copy, undone at the target after it
            store.update("fixes", {"fix_id": fix_id}, {"undo": {**(f["undo"] or {}), **gone}})
        if f["state"] == "reverted" or (not u and f["state"] in approvals.DONE):
            continue
        values = {"state": "handed_off", "undo": f["undo"] or {}}
        if s:
            values |= {"handoff_ref": s.get("ref") or f["handoff_ref"], "handed_off_at": f["handed_off_at"] or s["time"], "undo": {**values["undo"], **(s.get("undo") or {})}}
        if u:
            values |= {"state": "reverted", "undo": {**values["undo"], "undone_at_target": None, **gone}}
        elif f["type"] in approvals.PROVABLE:
            values |= {"state": "watching", "watch_until": util.iso(util.parse_ts(s["time"]) + timedelta(days=float(cfg.threshold("watch_days", 14))))}
        store.update("fixes", {"fix_id": fix_id}, values)
        (back if u else late).append(fix_id)
    # The case of a fix that was rolled back is open: a person decides what follows, as they had to before the restore.
    for case_id in sorted({fixes[i]["case_id"] for i in back}):
        c = store.get("cases", case_id)
        if c and c["state"] in ("prove", "close", "learn"):
            cases.set_state(store, case_id, "review", by, was=c["state"], note="a shipped fix was rolled back", closed_at=None)
    ask = [f["fix_id"] for f in store.select("fixes", {"state": ("in", list(PENDING))}, columns=["fix_id"])]
    if ask:
        store.update("fixes", {"fix_id": ("in", ask)}, {"state": "check_at_target"})
    # A draft that waited for a decision may have been approved and sent since. The log would say so, unless it was lost too.
    last = store.select("activity_log", {"action": ("in", ["pipeline.run", "intake.run"])}, columns=["time"], order="time desc", limit=1)
    warned = []
    if not log_kept or not last or last[0]["time"] < util.ago(hours=2):
        warned = [f["fix_id"] for f in store.select("fixes", {"state": ("in", ["drafted", "awaiting_approval"])}, columns=["fix_id"])]
        if warned:
            store.update("fixes", {"fix_id": ("in", warned)}, {"reason": MAYBE_SENT})
    # Fixes written and sent after the copy have no row any more. Their cases will be drafted again, so whoever
    # approves the new draft has to know that the person or the target already received one.
    lost = [i for i in sent if i not in fixes]
    return {"marked_as_sent": late, "rolled_back": back, "check_at_target": ask, "look_before_approving": warned, "sent_but_no_longer_on_record": lost}
