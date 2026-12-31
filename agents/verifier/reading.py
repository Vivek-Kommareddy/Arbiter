"""Which figure does an answer state, when it states more than one number?

`core/answer.py` reads the figure from the text alone. An investigation knows more: the question that was asked, the
metric's name and its unit. This is that reading with what the case knows. It still never guesses. Where it cannot be told which figure
answers the question, there is no figure and `ambiguous` is set; where one figure can be grouped two ways ("7.020 thousand"),
`other` holds the second way, and whoever compares it has to look at both.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from core import answer

_UNIT_OF_TIME = r"(?:day|week|month|quarter|year|period)"
_PERIOD = re.compile(rf"\b(?:the )?(?:last|previous|prior|this|current|past)(?: \d+| fiscal| calendar| full| complete| whole)* {_UNIT_OF_TIME}s?\b|\b(?:(?:fiscal )?year|quarter|month|week) to date\b", re.I)
_EARLIER = rf"(?:the )?(?:{_UNIT_OF_TIME} (?:before|prior|earlier)|(?:previous|prior|preceding) {_UNIT_OF_TIME})"
_BEFORE = re.compile(rf"(?:(?<=[.;!?]\s)|(?<=\n)|^)\s*(?:in |for |during )?{_EARLIER}\b(?:[^.;!?\n]|[.](?=\d))*(?:[.;!?](?=\s|$)|\n|$)", re.I)       # a sentence about the period before
_ASKED_FOR = re.compile(r"\bfor (?:the|that) (?:period|dates?|month|quarter|year|week)s? (?:that )?(?:you|we were) (?:asked|requested|specified|named|wanted)(?: about| for)?,?", re.I)
_COVERED = re.compile(r"(?:(?<=[.!?]\s)|(?<=\n)|^)\s*(?:across|over|among|from|covering|for|in|with) (?:all |the )?\d[\d,]*(?: [a-z]+){1,2}(?:(?:,? and|,) \d[\d,]*(?: [a-z]+){1,2})*,(?=\s)", re.I)      # "Across 12 branches and 340 accounts, ..." says what was covered
_RUN = re.compile(r"(?:(?<=[.;!?]\s)|(?<=\n)|^)\s*(?:the |this |that |your )?(?:sql |underlying )?(?:query|statement|sql|scan|job) (?:read|took|ran|scanned|used|processed|covered|finished|completed|joined)\b(?:[^.;!?\n]|[.](?=\d))*(?:[.;!?](?=\s|$)|\n|$)", re.I)      # a sentence about how the query ran
_LOOSE = re.compile(r"(?<![\d.,])([1-9]\d{0,2}\.\d{3})(?=\s?(?:k|m|bn|b|thousand|million|billion|trillion)\b)", re.I)
_SHORT = {"avg": "average", "pct": "percent", "qty": "quantity", "amt": "amount", "num": "number", "cnt": "count", "tot": "total", "ttl": "total", "rev": "revenue"}
_FOREIGN = re.compile(r"\d\.\d{3},\d|\d,\d{1,2}(?!\d)|\d\.\d{3}\.\d{3}")       # a comma stands for the decimal point somewhere in the text


@dataclass
class Figure:
    value: float | None = None
    unit: str | None = None             # as the answer names it
    scale: float | None = None          # 1000 for "7.02 thousand"
    ambiguous: bool = False             # figures are there, and it is not clear which one answers
    kind: str = "none"                  # number | none | list | table
    other: list = field(default_factory=list)       # the same digits, grouped another way

    def readings(self) -> list[float]:
        return [v for v in (self.value, *self.other) if v is not None]


def read(text: str | None, question: str = "", metric: str | None = None, unit: str | None = None, segment: str | None = None) -> Figure:
    """The figure `text` states in answer to `question`."""
    if not text:
        return Figure()
    text, metric = str(text), _called(metric, question or "")
    clear = _plainly(text, question or "")
    found = _taken(clear, metric, unit, segment)
    if found.ambiguous and clear != text and not _taken(text, metric, unit, segment).ambiguous:
        return _taken(text, metric, unit, segment)
    if found.value is None and found.ambiguous and _LOOSE.search(clear) and not _FOREIGN.search(clear):
        again = _taken(_LOOSE.sub(r"\g<1>0", clear), metric, unit, segment)      # with a fourth decimal it can only be a decimal point
        if again.value is not None:
            again.other = [again.value * 1000]
            return again
    return found


def _called(metric: str | None, question: str) -> str | None:
    """The metric's name, when the person used it. An id nobody says ("nrv_01") would make every sentence look like one about something else."""
    words = [_SHORT.get(w, w) for w in re.findall(r"[a-z]+", str(metric or "").lower())]
    asked = _words(question)
    return " ".join(words) if words and all(any(w[:4] == a[:4] for a in asked) for w in words if len(w) > 2) else None


def _plainly(text: str, question: str) -> str:
    """The text without the words that only place it in time: they are read as a comparison ("last month was") when they
    say no more than which period was asked for."""
    for said in sorted({m[0].lower() for m in _PERIOD.finditer(question)}, key=len, reverse=True):
        text = re.sub(rf"(?<=\d)\s{re.escape(said)}\b", "", text, flags=re.I)              # "was 3,082 last month": the word after a figure is read as what it counts
        text = re.sub(rf"\b{re.escape(said)}\b", "then", text, flags=re.I)
    if not re.search(rf"\b{_EARLIER}\b", question, re.I):
        rest = _BEFORE.sub(" ", text)
        text = rest if re.search(r"\d", rest) else text
    rest = _RUN.sub(" ", _COVERED.sub(" ", _ASKED_FOR.sub(" ", text)))
    return rest if re.search(r"\d", rest) else text


def _taken(text: str, metric, unit, segment) -> Figure:
    f = answer.read(text, metric, unit)
    if not f.ambiguous:
        return Figure(f.value, f.unit, f.scale, False, f.kind)
    if f.kind in ("list", "table"):
        items = f.items if len(f.items) == 1 else [i for i in f.items if segment and _words(i["label"]) == _words(segment)]
        if len(items) == 1 and len(answer.read(text[:text.find("|")] if f.kind == "table" else "", metric, unit).candidates) == 0:
            return Figure(items[0]["value"], items[0]["unit"], None, False, f.kind)       # one row is one figure; so is the row that was asked for
    whole = _whole(text, metric, unit) if f.kind == "number" and len(f.candidates) > 2 else None
    return whole or Figure(None, None, None, True, f.kind)


def _whole(text: str, metric, unit) -> Figure | None:
    """"First half 44, second half 56. Total: 100." The last figure is called the total and the others add up to it."""
    cut = [m.start() for m in re.finditer(r"\b(?:grand |overall )?total\b", text, re.I)]
    if len(cut) != 1:
        return None
    parts, total = answer.read(text[:cut[0]], metric, unit), answer.read(text[cut[0]:], None, unit)
    named = sum(parts.candidates)
    if total.value is None or len(parts.candidates) < 2 or abs(named - total.value) > 0.005 * abs(total.value):
        return None
    return Figure(total.value, total.unit, total.scale, False, "number")


def _words(text) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", str(text or "").lower()))
