"""The figure in an answer, with its unit and scale, and whether it is clear which figure answers the question.

Today this wraps `util.extract_number`: one figure or none. It does not look for a second candidate yet, so
`ambiguous` is None (not looked at), never False.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from core import util

KINDS = ("number", "none", "list", "table")


@dataclass
class AnswerFrame:
    kind: str = "none"
    value: float | None = None
    unit: str | None = None
    scale: float | None = None
    candidates: list = field(default_factory=list)
    ambiguous: bool | None = None
    items: list = field(default_factory=list)


def read(text: str | None, metric: str | None = None, unit: str | None = None) -> AnswerFrame:
    value = util.extract_number(text)
    return AnswerFrame() if value is None else AnswerFrame("number", value, candidates=[value])
