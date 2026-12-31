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
    store.update_setting(key, lambda _: value, by)
    activity(store, by, "setting.changed", key, {"value": value} if not isinstance(value, dict) or len(str(value)) < 4000 else {"keys": sorted(value)})


def read(store, viewer: str | None = None, where: dict | None = None, order: str = "time desc", limit: int | None = None, offset: int | None = None) -> list[dict]:
    """The one way to read the log for a person. `viewer` is who is reading; stream E decides here what each role may see."""
    return store.select("activity_log", where, order=order, limit=limit, offset=offset)
