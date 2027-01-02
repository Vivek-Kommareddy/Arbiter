"""The append-only activity log. Every component writes here from its first version."""
from __future__ import annotations

import hashlib
import json
import threading

from core import util


def activity(store, actor: str, action: str, subject: str = "", detail: dict | None = None, cost: float = 0.0) -> None:
    store.insert("activity_log", {
        "activity_id": util.new_id("act"), "time": util.iso(), "actor": actor, "action": action,
        "subject": subject or "", "detail": detail or {}, "cost": float(cost)})
    follow(store, action, subject, detail)


def follow(store, action: str, subject: str, detail: dict | None) -> None:
    """What an entry brings with it, whichever way it was written (here, or as an effect of core/intents.py). A case that
    takes in a question remembers whose it was, for as long as the case lives."""
    if action in ("case.opened", "case.joined", "case.reopened") and (detail or {}).get("turn_id"):
        from core import privacy
        privacy.remember_asker(store, subject, detail["turn_id"])


def setting(store, key: str, default=None):
    row = store.get("settings", key)
    return default if row is None else row["value"]


def digest_of(value) -> str:
    """A fingerprint of a stored value, the same however its keys are ordered."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode()).hexdigest()


def change_setting(store, key: str, fn, by: str):
    """Change a setting from its present value, and log what it became with the fingerprints of the old and new value.

    `fn(old value or None)` runs again when somebody else changed the setting first, so neither change is lost."""
    seen = {}

    def change(old):
        seen["before"] = None if old is None else digest_of(old)
        new = fn(old)
        if util.finite(new) != new:
            raise ValueError("a setting takes ordinary numbers only: this one is not a number, or has no end")
        return new
    value = store.update_setting(key, change, by)
    # A `privacy.` setting lists people by hash and questions by key. The log can never be erased from, so it gets the fingerprints only.
    said = {} if key.startswith("privacy.") else {"value": value} if not isinstance(value, dict) or len(str(value)) < 4000 else {"keys": sorted(value)}
    activity(store, by, "setting.changed", key, {**said, "before": seen["before"], "after": digest_of(value)})
    return value


def set_setting(store, key: str, value, by: str) -> None:
    change_setting(store, key, lambda _: value, by)


# What only governance and admins read, on the audit screen. Other staff see the work on the cases, not who was refused,
# who read what, or how the switches were changed.
AUDIT_ONLY = ("auth.", "audit.", "restricted.", "setting.", "change.", "duties.", "gate.", "seal.", "privacy.", "source.", "features.")


def read(store, viewer=None, where: dict | None = None, order: str = "time desc", limit: int | None = None, offset: int | None = None) -> list[dict]:
    """The one way to read the log for a person. `viewer` is the signed-in person ({"roles": [...]}); None is Arbiter itself.

    What staff typed is in the log only as a note's id; it is put back for people on staff. Entries about access and
    settings are for governance and admins."""
    rows = store.select("activity_log", where, order=order, limit=limit, offset=offset)
    return rows if viewer is None else visible(store, viewer, rows)


def visible(store, viewer, rows: list[dict]) -> list[dict]:
    """Log entries as this person may read them. Anyone without a role in Arbiter reads none."""
    from core import privacy
    roles = set(viewer.get("roles") or ()) if isinstance(viewer, dict) else set()
    if not roles:
        return []
    if not roles & {"governance", "admin"}:
        rows = [r for r in rows if not str(r["action"]).startswith(AUDIT_ONLY)]
    gate = privacy.gate_for(store, viewer)
    gate._find(gate._names(rows))
    return gate.apply([r for r in rows if not gate.hides(r)])


# ---- refusals ----------------------------------------------------------------------------------------------------
_refused: dict[tuple, int] = {}
_lock = threading.Lock()


def refused(store, person: str, what: str, status: int, why: str = "") -> None:
    """Record that somebody was refused. In summary: the first refusal of an hour, then the 10th, the 100th and so on,
    each with the count so far, so that a person who keeps trying is seen and cannot fill the log."""
    hour = util.iso()[:13]
    with _lock:
        for k in [k for k in _refused if k[0] != hour] if len(_refused) > 5000 else []:
            del _refused[k]
        if len(_refused) > 20000:
            return
        k = (hour, id(store), person, what, status)
        n = _refused[k] = _refused.get(k, 0) + 1
    if n == 1 or (n >= 10 and str(n).strip("0") == "1"):
        activity(store, person, "auth.refused", "", {"what": what, "status": status, "hour": hour, "count": n, **({"why": why[:200]} if why else {})})
