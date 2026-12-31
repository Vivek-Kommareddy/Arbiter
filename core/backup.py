"""Copies of Arbiter's own tables, and the way back.

`backup` copies every table as it was at one moment, beside the table itself, so whoever may not read a table may not
read its copy. `restore` puts a copy back and leaves Arbiter in recovery mode: the stop switch is on, so nothing is
investigated or sent until an admin has looked and releases it.

After a restore the tables are older than the world. What Arbiter sent since the copy was made has still been
received. So nothing that was approved, or being sent, is sent again by itself:

* the append-only tables only gain rows, so the log still knows every send made since the copy: such a fix is marked
  as sent;
* an approved or half-sent fix the log cannot account for becomes `check_at_target`: a person looks, and settles it from the approval desk;
* where the log itself was lost, every draft still waiting says that it may have been sent already;
* auto mode is off until an admin turns it on again;
* the intake checkpoints go back to the time of the copy, so every complaint since is read again.

This protects against a bad change, a bad deletion or a bad release. It does not protect against losing the schema or
the catalog itself: the copies sit there too. UNTESTED in a workspace.
"""
from __future__ import annotations

from datetime import timedelta

from board.schema import SCHEMA_VERSION, TABLES
from core import approvals, breaker, controls, queue, util
from core.config import effective
from core.log import activity

ACTOR = "backup"
KEEP = 7                                    # copies kept; the job runs once a day
SKIPPED = ("spans", "metrics")              # measurements of the running system: they say nothing about any case
PENDING = ("approved", "sending", "failed")
MAYBE_SENT = "A backup was put back and the log since then is missing: this may already have been sent. Look at the target before approving it."


class RestoreError(ValueError):
    pass


def tables() -> list[str]:
    return [t for t in TABLES if t not in SKIPPED]


def listing(store) -> list[dict]:
    """The copies that can be restored, newest first. A copy counts once its entry is in the log, written last."""
    gone = {a["subject"] for a in store.select("activity_log", {"action": "backup.removed"}, columns=["subject"])}
    return [{"backup_id": a["subject"], "at": a["time"], **(a["detail"] or {})} for a in store.select("activity_log", {"action": "backup.made"}, order="time desc") if a["subject"] not in gone]


def backup(store, cfg) -> dict:
    """Copy every table, then remove the copies that are too old. A copy that did not finish is never offered."""
    copy_id, started = "b" + util.now().strftime("%Y%m%d%H%M%S") + util.new_id("x")[-4:], util.iso()
    names = tables()
    store.copy_out(copy_id, names)
    rows = {t: store.copy_count(copy_id, t) for t in names}
    activity(store, ACTOR, "backup.made", copy_id, {"started": started, "schema_version": SCHEMA_VERSION, "rows": rows})
    limit = util.ago(days=min(KEEP, float(cfg.get("privacy.retention_days", 90) or 90)))
    old = [b for n, b in enumerate(listing(store)) if n >= KEEP or (n and b["at"] < limit)]
    for b in old:           # a copy holds question text, so it is not kept longer than it is of use
        store.copy_drop(b["backup_id"], list(b.get("rows") or names))
        activity(store, ACTOR, "backup.removed", b["backup_id"], {})
    return {"backup_id": copy_id, "tables": len(names), "rows": sum(rows.values()), "removed": len(old)}


def restore(store, cfg, backup_id: str, by: str = "recovery") -> dict:
    """Put one copy back, in recovery mode. Safe to run again if it was cut short: every step gives the same result."""
    chosen = next((b for b in listing(store) if b["backup_id"] == backup_id), None)
    if chosen is None:
        raise RestoreError("there is no finished backup with that id")
    made = chosen.get("started") or chosen["at"]
    controls.set_stop(store, True, by, "A backup is being put back. Nothing runs or leaves until an admin has checked the recovery and releases this.")
    known = [t for t in tables() if t in (chosen.get("rows") or {})]
    for t in known:
        if t != "settings":
            store.copy_back(backup_id, t)
    changed = _settings(store, cfg, backup_id, made, by)
    store.ensure_schema()
    import migrations
    migrated = migrations.run(store)

    leased = store.count("work", {"state": "leased"})
    if leased:
        store.update("work", {"state": "leased"}, {"state": "queued", "lease_owner": None, "lease_until": None, "attempts": 0, "updated_at": util.iso()})
    breaker.reset(store, by)
    queue.release_ready(store)
    sends = _settle_sends(store, effective(cfg, store), made)
    out = {"backup_id": backup_id, "made_at": made, "at": util.iso(), "by": by, "settings_put_back": changed, "migrated": migrated, **sends}
    store.update_setting("recovery", lambda _: {"on": True, **out}, by)
    activity(store, by, "backup.restored", backup_id, out)
    return out


def _settings(store, cfg, backup_id: str, made: str, by: str) -> list[str]:
    """The settings of the copy, except what would let something happen before a person has looked."""
    was = {r["key"]: r for r in store.select("settings")}
    rows = {r["key"]: r for r in store.copy_rows(backup_id, "settings")}
    for key in ("stop_switch", "recovery"):
        if key in was:
            rows[key] = was[key]
    now = util.iso()
    flags = dict((rows.get("features") or {}).get("value") or {})
    if flags.get("auto_mode") or cfg.flag("auto_mode"):
        rows["features"] = {"key": "features", "value": {**flags, "auto_mode": False}, "updated_by": by, "updated_at": now, "version": 0}
    for key, r in rows.items():
        if key.startswith("intake.watermark.") and r["value"] and r["value"] > made:
            r["value"] = made
        # Versions only go up: whoever read a setting before the restore must not write over it afterwards.
        r["version"] = max(int(r.get("version") or 0), int((was.get(key) or {}).get("version") or 0)) + 1
    store.upsert_many("settings", list(rows.values()))
    extra = [k for k in was if k not in rows]
    if extra:
        store.delete("settings", {"key": ("in", extra)})
    return sorted(k for k in set(was) | set(rows) if not k.startswith(("intake.", "health.", "reconcile.")) and (was.get(k) or {}).get("value") != (rows.get(k) or {}).get("value"))[:100]


def _settle_sends(store, cfg, made: str) -> dict:
    """What has left since the copy is marked as sent; what may have left is a question for a person."""
    sent: dict[str, dict] = {}
    for a in store.select("activity_log", {"action": ("in", ["fix.sent", "fix.handed_off"]), "time": (">=", util.iso(util.parse_ts(made) - timedelta(minutes=30)))}, order="time asc"):
        sent[a["subject"]] = {**sent.get(a["subject"], {}), **{k: v for k, v in (a["detail"] or {}).items() if k in ("ref", "undo")}, "time": a["time"]}
    fixes = {f["fix_id"]: f for f in store.select("fixes", {"fix_id": ("in", sorted(sent))}, columns=["fix_id", "case_id", "state", "type", "undo"])} if sent else {}
    late, undone = [], {a["subject"] for a in store.select("activity_log", {"action": "fix.rolled_back", "time": (">=", made)}, columns=["subject"])}
    for fix_id, f in fixes.items():
        if f["state"] in approvals.DONE or f["state"] == "reverted":
            continue
        s = sent[fix_id]
        values = {"state": "reverted" if fix_id in undone else "handed_off", "handoff_ref": s.get("ref"), "handed_off_at": s["time"], "undo": {**(f["undo"] or {}), **(s.get("undo") or {})}}
        if values["state"] == "handed_off" and f["type"] in approvals.PROVABLE:
            values |= {"state": "watching", "watch_until": util.iso(util.parse_ts(s["time"]) + timedelta(days=float(cfg.threshold("watch_days", 14))))}
        store.update("fixes", {"fix_id": fix_id}, values)
        late.append(fix_id)
    ask = [f["fix_id"] for f in store.select("fixes", {"state": ("in", list(PENDING))}, columns=["fix_id"])]
    if ask:
        store.update("fixes", {"fix_id": ("in", ask)}, {"state": "check_at_target"})
    # A draft that waited for a decision may have been approved and sent since. The log would say so, unless it was lost too.
    last = store.select("activity_log", {"action": ("in", ["pipeline.run", "intake.run"])}, columns=["time"], order="time desc", limit=1)
    warned = []
    if not last or last[0]["time"] < util.ago(hours=2):
        warned = [f["fix_id"] for f in store.select("fixes", {"state": ("in", ["drafted", "awaiting_approval"])}, columns=["fix_id"])]
        if warned:
            store.update("fixes", {"fix_id": ("in", warned)}, {"reason": MAYBE_SENT})
    # Fixes written and sent after the copy have no row any more. Their cases will be drafted again, so whoever
    # approves the new draft has to know that the person or the target already received one.
    lost = [i for i in sent if i not in fixes]
    return {"marked_as_sent": late, "check_at_target": ask, "look_before_approving": warned, "sent_but_no_longer_on_record": lost}
