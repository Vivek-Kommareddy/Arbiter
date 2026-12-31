"""Two people for a sensitive change (setting `duties.two_person`, which the app cannot edit).

NOT BUILT YET: no conflict is ever reported and a request is applied at once, as today.
"""
from __future__ import annotations

from core.log import set_setting

APPLY = {"setting": lambda store, subject, change, by: set_setting(store, subject, change["value"], by)}     # action -> how it is carried out


def conflict(store, action: str, subject: str, person: str) -> str | None:
    """Why this person may not take this action on this subject, or None when they may."""
    return None


def request(store, action: str, subject: str, change: dict, by: str, reason: str) -> dict:
    """Ask for a change. Returns its state: `applied`, or `unknown_action` when nothing was done."""
    if action not in APPLY:
        return {"state": "unknown_action", "request_id": None}
    APPLY[action](store, subject, change, by)
    return {"state": "applied", "request_id": None}
