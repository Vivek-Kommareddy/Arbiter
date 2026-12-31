"""Leave a dependency alone for a while once it keeps failing (settings `breaker.*`).

NOT BUILT YET: every breaker is closed, so every call goes through as it does today.
"""
from __future__ import annotations


def allow(dependency: str) -> bool:
    """May this dependency be called now?"""
    return True


def record(dependency: str, ok: bool) -> None:
    """Tell the breaker how a call went."""


def status(store) -> dict:
    """Dependencies that are not closed, each with its state. Empty: none."""
    return {}
