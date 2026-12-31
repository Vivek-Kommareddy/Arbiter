"""Periods as dates. A period runs from its start up to, and not including, its end.

NOT BUILT YET. Every period is None: not known.
"""
from __future__ import annotations

from core.platform import Interval


def interval_of(predicates: list, at: str | None, tz: str = "UTC", fiscal: int | None = None) -> Interval | None:
    """The period a list of date predicates keeps, as of `at`. None when it cannot be worked out."""
    return None


def window(token: str | None, at: str | None, fiscal: int | None = None) -> Interval | None:
    """The dates behind a window name such as `last_quarter`, as of `at`. None when it cannot be worked out."""
    return None
