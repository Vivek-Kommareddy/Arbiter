"""The append-only activity log. Every component writes here from its first version."""
from __future__ import annotations

from core import util


def activity(store, actor: str, action: str, subject: str = "", detail: dict | None = None, cost: float = 0.0) -> None:
    store.insert("activity_log", {
        "activity_id": util.new_id("act"), "time": util.iso(), "actor": actor, "action": action,
        "subject": subject or "", "detail": detail or {}, "cost": float(cost)})


def setting(store, key: str, default=None):
    row = store.get("settings", key)
    return default if row is None else row["value"]


def set_setting(store, key: str, value, by: str) -> None:
    store.upsert("settings", {"key": key, "value": value, "updated_by": by, "updated_at": util.iso()})
    activity(store, by, "setting.changed", key, {"value": value} if not isinstance(value, dict) or len(str(value)) < 4000 else {"keys": sorted(value)})
