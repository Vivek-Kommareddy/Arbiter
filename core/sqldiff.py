"""A query's shape against the certified route, one part at a time.

NOT BUILT YET. Every part is `cannot_tell`, so no cause and no all-clear can come from here.
"""
from __future__ import annotations

from dataclasses import dataclass

from core.platform import CertifiedRoute, Interval
from core.sqlshape import QueryShape

PARTS = ("source", "measure", "aggregate", "window", "filter", "join", "grain", "rows", "agent")
OUTCOMES = ("same", "different", "cannot_tell")


@dataclass
class Part:
    """One compared part. The fields fit the `sql_part` finding (board/findings.py)."""
    part: str
    outcome: str = "cannot_tell"
    relation: str = "none"
    expected: str | None = None
    found: str | None = None
    expected_window: Interval | None = None
    found_window: Interval | None = None


def compare(shape: QueryShape, route: CertifiedRoute | None) -> list[Part]:
    return [Part(p) for p in PARTS]


def headline(parts: list[Part]) -> str:
    """The one kind a `sql_diff` finding reports: the leading difference, `none`, or `unclear`."""
    return "unclear"
