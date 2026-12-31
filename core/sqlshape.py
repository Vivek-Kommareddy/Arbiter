"""What a SQL statement reads, as a typed shape: its tables, measure, period, filters and joins.

NOT BUILT YET. Every statement is `unreadable` with the reason `not_built`, so nothing is concluded from it.
Today's reader is core/sqlscan.py.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from core.platform import Interval

QUALITY = ("exact", "partial", "unreadable")


@dataclass
class QueryShape:
    """`quality` says how far the shape may be trusted: only `exact` can clear or accuse on its own."""
    quality: str = "unreadable"
    reasons: list = field(default_factory=list)
    tables: list = field(default_factory=list)
    lineage: dict = field(default_factory=dict)         # output column -> the source columns its value comes from
    aggregates: list = field(default_factory=list)
    window: Interval | None = None
    filters: dict = field(default_factory=dict)
    joins: list = field(default_factory=list)
    flags: list = field(default_factory=list)


def read(sql: str | None, at: str | None, tz: str = "UTC", fiscal: int | None = None) -> QueryShape:
    """The shape of one statement, with relative dates worked out as of `at`. `fiscal` is the first month of the fiscal year."""
    return QueryShape(reasons=["not_built"])
