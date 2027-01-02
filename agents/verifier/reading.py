"""Which figure does an answer state, when it states more than one number?

`core/answer.py` reads the figure from the text alone. An investigation knows more: the question that was asked, the
metric's name and its unit. This is that reading with what the case knows, by two rules and no list of sentences:

* A figure belongs to the period its own part of the sentence names. "Previous month: 5,000. Current month: 6,000." answers
  a question about last month with 5,000. A figure is set aside only when it is named for another period than the one asked
  about, and only when another figure is named for the one asked about.
* A number that counts something neither the question nor the metric speaks of ("340 accounts", "3 seconds") is no answer.

It never guesses. Where it cannot be told which figure answers the question, there is no figure and `ambiguous` is set;
where one figure can be grouped two ways ("7.020 thousand"), `other` holds the second way, and a check that agrees with
that one alone settles nothing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from core import answer
from core.platform import Interval

_LOOSE = re.compile(r"(?<![\d.,])([1-9]\d{0,2}\.\d{3})(?=\s?(?:k|m|bn|b|thousand|million|billion|trillion)\b)", re.I)
_SHORT = {"avg": "average", "pct": "percent", "qty": "quantity", "amt": "amount", "num": "number", "cnt": "count", "tot": "total", "ttl": "total", "rev": "revenue"}
_DASH = re.compile(r"(?<!\bwas)(?<!\bis)(?<!\bat)(?<!\bto)(?<!\bof)(?<=[a-z)]) [-–—] (?=[$€£¥₹]?\d)", re.I)      # "Last month - $5,000": a dash, and no minus
_LINE = re.compile(rf"(?<=\d)(?=[ \t]*\n\s*(?!{answer._NAMED_SCALE}\b)[^\W\d_])", re.I)           # a line that ends with its figure: the word below is not what it counts, unless it is its scale
_FOREIGN = re.compile(r"\d\.\d{3},\d|\d,\d{1,2}(?!\d)|\d\.\d{3}\.\d{3}")       # a comma stands for the decimal point somewhere in the text


@dataclass
class Figure:
    value: float | None = None
    unit: str | None = None             # as the answer names it
    scale: float | None = None          # 1000 for "7.02 thousand"
    ambiguous: bool = False             # figures are there, and it is not clear which one answers
    kind: str = "none"                  # number | none | list | table
    other: list = field(default_factory=list)       # the same digits, grouped another way
    summed: bool = False                # called the total, and the other figures add up to it

    def readings(self) -> list[float]:
        return [v for v in (self.value, *self.other) if v is not None]

    def beside(self, value: float, unit: str | None = None) -> "Figure":
        """The same figure in the terms of a check that says `value`. "12.5%" is 0.125 to a measure that holds a fraction,
        and 250 basis points are 2.5 percent. With no unit given, a share of one is told from a percentage by its size."""
        per = {"percent": 1.0, "basis_points": 100.0}.get(self.unit)
        if self.value is None or per is None or unit not in (None, "percent", "basis_points", *FRACTION):
            return self
        ways = {"percent": [per], "basis_points": [per / 100]}.get(unit) or [per * 100] if unit else [1.0, per, per * 100][per == 1.0:] if abs(value) <= 1 else [1.0, per]
        far = lambda d: abs(_log(self.value / d) - _log(value))  # noqa: E731
        d = min(ways, key=far)
        return self if d == 1.0 else replace(self, value=self.value / d, other=[v / d for v in self.other], unit=unit or ("percent" if d == per else None))


FRACTION = ("fraction", "ratio", "share", "proportion")


def _log(v: float) -> float:
    from math import log10
    return log10(max(abs(v), 1e-12))


def read(text: str | None, question: str = "", metric: str | None = None, unit: str | None = None, segment: str | None = None, dates=None, asked: Interval | None = None) -> Figure:
    """The figure `text` states in answer to `question`. `dates` turns the name of a period (`last_month`, `2026_03`) into its
    days, `asked` is the period asked about: with them "March" and "last month" are known to be one period or two."""
    if not text:
        return Figure()
    text, metric = re.sub(r"\*\*|__(?=\S)|(?<=\S)__|`", "", str(text)[:answer.MAX_CHARS]).translate(answer._SPACES), _called(metric, question or "")
    text = _LINE.sub(".", _DASH.sub(": ", text))
    told = _Told(question or "", metric, "percent" if unit in FRACTION else unit, segment, dates, asked)          # a rate is written as one, however the measure holds it
    got = _rows(text, told) or _by_period(text, told) or _taken(text, told)
    if got.value is not None and got.scale is None and got.unit not in ("percent", "basis_points") and answer._MULTIPLIED.search(text):
        return Figure(ambiguous=True, kind="number")        # "Unit: 1,000 USD", wherever it stands
    if got.value is not None and got.kind == "number" and (got.unit or "").rstrip("s") not in answer._TIME_UNITS and _counts_another(got, told):
        return Figure(ambiguous=True, kind="number")        # "There were 340 accounts." says how many accounts, and orders were asked for
    return got


@dataclass
class _Told:
    """What the case knows about the question."""
    question: str
    metric: str | None
    unit: str | None
    segment: str | None
    dates: object = None
    asked: Interval | None = None

    def __post_init__(self):
        self.periods = {t for _, _, t in _periods(self.question)} - {ASKED}

    def of(self, period: str) -> str:
        """Is a period named in the answer the one asked about? asked | other | before (the one before whichever is meant) | "" when it cannot be told."""
        if period in (ASKED, BEFORE):
            return "asked" if period == ASKED or BEFORE in self.periods else "before"
        if len(self.periods) > 1 or not self.periods and not self.asked:
            return ""
        mine = next(iter(self.periods), None)
        if period == mine:
            return "asked"
        days = [self.dates(p) if self.dates and p else None for p in (mine, period)]
        days[0] = days[0] or self.asked
        if _bare(period) or _bare(mine):
            if _bare(period) and _bare(mine):
                return "other" if period[0] == mine[0] else ""
            month, whole = (period, days[0]) if _bare(period) else (mine, days[1])
            if not whole or month[0] != "m" or not 28 <= (whole.end - whole.start).days <= 31 or whole.start.day != 1:
                return ""
            return "asked" if whole.start.month == int(month[1:]) else "other"
        if all(days):
            return "asked" if days[0] == days[1] else "other"
        names = {mine, period}
        return "other" if all(re.fullmatch(rf"(?:last|this|next)_{_UNIT}|{_UNIT}_before_last|a_year_ago", p or "") for p in names) else ""


# ---- the periods a text names ------------------------------------------------------------------------
ASKED, BEFORE, UNTOLD = "asked", "before", "untold"
_UNIT = r"(?:day|week|month|quarter|half|year)"
_ANY = r"(?:day|week|month|quarter|half|year|period|dates?|time|range|window|time ?frame)"
_FULL = r"(?:(?:full|complete|completed|whole|entire|calendar) )*"
_LAST = r"(?:last|previous|prior|past|preceding)"
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_TIMES = [(re.compile(p, re.I), name) for p, name in (
    (rf"\b(?:the|that|those|these|your) {_ANY}s? (?:that )?(?:you|we were|I was) (?:\w+ )?(?:asked|ask|requested|specified|named|wanted|mentioned|gave|meant)(?: (?:about|for))?\b", lambda m: ASKED),
    (rf"\b(?:the |your )?(?:requested|specified|stated) {_ANY}s?\b|\b(?:the |that |those )?{_ANY}s? (?:in|of|from) (?:your|the) question\b|\bthe {_ANY}s? in question\b", lambda m: ASKED),
    (rf"\b(?:the )?same (?:{_UNIT}|period|time) (?:(?:of |in )?(?:the )?{_LAST} year|a year (?:ago|earlier|before)|the year before)\b|\bthis time last year\b|\ba year (?:ago|earlier)\b", lambda m: "a_year_ago"),
    (rf"\b(?:the )?({_UNIT}) before (?:last|the last|that)\b", lambda m: BEFORE if m[0].endswith("that") else f"{m[1]}_before_last".lower()),
    (rf"\b(?:(?:the|a|an|one) )?(?:{_UNIT}|period|time) (?:before|prior|earlier)\b|\b(?:the )?{_LAST} (?:period|time)\b", lambda m: BEFORE),
    (rf"\b{_LAST} (\d{{1,3}}) {_FULL}({_UNIT})s?\b", lambda m: f"last_{m[1]}_{m[2]}s".lower()),
    (rf"\b{_LAST} {_FULL}(fiscal )?{_FULL}({_UNIT})\b(?!s)", lambda m: f"last_{'fiscal_' if m[1] else ''}{m[2]}".lower()),
    (rf"\b(?:this|current|ongoing|present) {_FULL}(fiscal )?{_FULL}({_UNIT})\b(?!s)(?: (?:so far|to date))?", lambda m: f"this_{'fiscal_' if m[1] else ''}{m[2]}".lower()),
    (rf"\b(?:the )?(fiscal )?({_UNIT})(?: |-)to(?: |-)date\b", lambda m: f"this_{'fiscal_' if m[1] else ''}{m[2]}".lower()),
    (r"\b([wmqy])td\b", lambda m: "this_" + {"w": "week", "m": "month", "q": "quarter", "y": "year"}[m[1].lower()]),
    (rf"\bnext {_FULL}({_UNIT})\b", lambda m: f"next_{m[1]}".lower()),
    (r"(?<!as of )\b(today|yesterday)\b", lambda m: {"today": "this_day", "yesterday": "last_day"}[m[1].lower()]),
    (rf"(?<!\d )(?<!\dst )(?<!\dnd )(?<!\drd )(?<!\dth )\b({answer._MONTH})\b\.?,?(?: (\d{{4}}))?(?![\w-]|,? \d{{1,2}}\b|\.\d)", lambda m: _month(m)),
    (r"\bQ([1-4])(?:[ ,/-]+((?:19|20)\d\d))?\b", lambda m: f"{m[2]}_q{m[1]}" if m[2] else f"q{m[1]}"),
    (r"\b((?:19|20)\d\d)[- ]?Q([1-4])\b", lambda m: f"{m[1]}_q{m[2]}"),
    (r"\b(?:in|for|during|calendar|full-year|over) ((?:19|20)\d\d)\b(?![.,-]?\d)", lambda m: m[1]))]


def _month(m) -> str | None:
    if m[1].islower() and len(m[1]) < 6 and m[1].lower() in ("may", "march", "mar", "sep", "dec", "jan"):
        return None             # "it may be"
    n = _MONTHS.index(m[1][:3].lower()) + 1
    return f"{m[2]}_{n:02d}" if m[2] else f"m{n:02d}"


def _bare(token: str | None) -> bool:
    """A month or a quarter with no year said."""
    return bool(token and re.fullmatch(r"m\d\d|q\d", token))


def _periods(text: str) -> list[tuple[int, int, str]]:
    """Every period the text names, in order: (where it starts, where it ends, its name). The first pattern that fits a place has it."""
    out: list = []
    for pattern, name in _TIMES:
        for m in pattern.finditer(text):
            token = name(m) if not any(m.start() < e and s < m.end() for s, e, _ in out) else None
            if token:
                out.append((m.start(), m.end(), token))
    return sorted(out)


_DATED = re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)? (?:of )?{answer._MONTH}\b|\b{answer._MONTH} \d{{1,2}}\b|\b(?:19|20)\d\d\b|\b\d{{1,2}}[./]\d{{1,2}}\b", re.I)
_ASKING = set("and but or so then now ok okay also just only again same what how about was were is are did it that this for in on at over during of from the a an figure number value show give me tell please thanks".split())


def names_its_period(text: str | None, known: tuple = (), window: str | None = None, dates=None, asked: Interval | None = None) -> bool | None:
    """Does this turn say itself which days it asks about? False: it leaves that to the turns before. None: nobody here can tell.

    A word of time is not yet the period of the figure: "I need it today", "you told me 5M last month", "the month before that". So
    it counts only where the turn names one period, that is the one asked about, and every other word is one that asks or is `known`:
    the metric, the segment."""
    text = str(text or "")
    found = [p for p in _periods(text) if p[2] not in (ASKED, BEFORE, "a_year_ago")]
    rest = text
    for a, b, _ in _periods(text):
        rest = rest[:a] + " " * (b - a) + rest[b:]
    if not found and not _DATED.search(rest):
        return False
    said = {w for k in known for w in re.findall(r"\w+", str(k or "").lower().replace("_", " "))} | _ASKING
    if len(found) != 1 or len(found) != len(_periods(text)) or not set(re.findall(r"\w+", rest.lower())) <= said:
        return None
    return True if found[0][2] == window or _Told("", None, None, None, dates, asked).of(found[0][2]) == "asked" else None


# ---- the figure that belongs to the period asked about --------------------------------------------------
@dataclass
class _Placed:
    figure: object
    period: str                 # asked | other | before | untold: its sentence names several | ""
    piece: str                  # its own part of the sentence
    subject: bool = True        # whether the part says what the figure is, or leaves that to the part before


def _by_period(text: str, told: _Told) -> Figure | None:
    """The figure named for the period asked about, or no figure when the one that would be read is named for another. None: the periods named settle nothing."""
    placed = [p for p in _placed(text, told) if not _counts_another(p.figure, told)]
    named = {p.period for p in placed}
    if len(told.periods) > 1:
        both = {t for _, _, t in _periods(text)} & told.periods
        return Figure(ambiguous=True, kind="number") if len(both) > 1 and len(placed) > 1 else None
    if not named & {"asked", "other", "before", UNTOLD}:
        return None
    mine, rest = [p for p in placed if p.period == "asked"], [p for p in placed if p.period != "asked"]
    open_ = [p for p in rest if p.period in ("", UNTOLD) and p.figure.role != "compared" and not _of_another(p, told)]
    if mine and rest and not open_:
        if any(not p.subject for p in mine) or not told.metric and any(_foreign(p.piece, told) for p in mine) or answer._HEADER.search(text) or answer._IN_THOUSANDS.search(text):
            return Figure(ambiguous=True, kind="number")       # "gross revenue was 6,000 this month and 5,000 last month": the subject is left to the first part, and it is another one
        return _taken(". ".join(p.piece for p in mine), told)
    got = _taken(text, told)
    if got.value is None:
        return got
    at = {p.period for p in placed if any(abs(p.figure.value - v) <= 1e-9 * max(1.0, abs(v)) for v in got.readings())}
    if got.summed and not named & {"other", "before"}:
        return got
    away = bool(at) and "asked" not in at and (UNTOLD in at or at <= {"other", "before"} and (len(placed) > 1 or bool(answer._NOT_THERE.search(text)) or any(told.of(t) == "asked" for _, _, t in _periods(text))) or bool([p for p in mine if not _of_another(p, told)]))
    return Figure(ambiguous=True, kind="number") if away else got


_JOINED = re.compile(r"^(?:\W|\b(?:and|but|while|whereas|then|up|down|compared (?:with|to)|relative to|against|versus|vs|from|than|over|on|to)\b)+", re.I)
_NEXT = re.compile(r"\s?(?:,?\s?(?:in|for|during|over|within|as of) |\()?(?:the )?\s?$", re.I)


def _placed(text: str, told: _Told) -> list[_Placed]:
    """Every figure that could be the answer, with the period its part of the sentence names. A period belongs to a figure when
    it is the only one in the sentence, when the two take turns, or when it stands right beside it."""
    times, out, veiled = _periods(text), [], text
    for s, e, _ in times:
        veiled = veiled if re.search(r"\d", text[s:e]) else veiled[:s] + "\x00" * (e - s) + veiled[e:]       # "from 5,000 last month" counts no months
    figures = [f for f in answer._figures(veiled) if f.role in ("value", "doubt", "compared")]
    figures = [f for i, f in enumerate(figures) if not (i and answer._close(figures[i - 1], f) and re.fullmatch(r"[\s(≈~=,]*(?:about |or |approximately )?", text[figures[i - 1].end:f.start]))]
    cuts = [0, *(m.end() for m in re.finditer(r"[.;!?](?=\s|$)|\n", text)), len(text)]
    for a, b in zip(cuts, cuts[1:]):
        fs, ts = [f for f in figures if a <= f.start < b], [t for t in times if a <= t[0] < b]
        if not fs:
            continue
        turns = [k for _, k in sorted([(f.start, "f") for f in fs] + [(t[0], "t") for t in ts])]
        own: list = [None] * len(fs)
        if len({t[2] for t in ts}) == 1 and len(fs) == 1:
            own = [ts[0]]
        elif len(ts) == len(fs) > 1 and all(x != y for x, y in zip(turns, turns[1:])):
            gaps = [text[f.end:t[0]] for f, t in zip(fs, ts if turns[0] == "f" else ts[1:])]
            fits = all(not re.search(r"[,;:]|\b(?:and|but)\b", g) for g in gaps) if turns[0] == "f" else not any(_NEXT.fullmatch(g) for g in gaps)
            own = list(ts) if fits else own             # "against last month, 6,000 this month and 5,000": the first period is no figure's
        else:
            for t in ts:
                near = next((i for i, f in enumerate(fs) if f.end <= t[0] and _NEXT.fullmatch(text[f.end:t[0]])), None)
                near = next((i for i, f in enumerate(fs) if f.start >= t[1]), None) if near is None and t is ts[0] and turns[:2] == ["t", "f"] else near
                if near is not None:
                    own[near] = ("", "", "") if own[near] and own[near][2] != t[2] else t
            if len(fs) == 1 and not own[0]:          # "against last month, net revenue this month was 6,000": the last one named in the figure's own part
                part = max([a, *(a + m.end() for m in re.finditer(r"[,;:]\s", text[a:fs[0].start]))])
                own = [next((t for t in reversed(ts) if part <= t[0] and t[1] <= fs[0].start), None)]
            elif len({t[2] for t in ts}) > 1:
                own = [t or (0, 0, UNTOLD) for t in own]
        for i, f in enumerate(fs):
            others = [x for j, x in enumerate(fs) if j != i]
            marks = [(x.start, x.end) for x in others] + [(t[0], t[1]) for t in ts if t is not own[i]]
            start, end = max([a, *(e for _, e in marks if e <= f.start)]), min([b, *(s for s, _ in marks if s >= f.end)])
            piece = _JOINED.sub("", text[start:end]) if start > a else text[start:end]
            p = _Placed(f, UNTOLD if own[i] and own[i][2] == UNTOLD else told.of(own[i][2]) if own[i] and own[i][2] else "", piece)
            if own[i] and p.period == "asked" and _held_against(text, own[i][0], own[i][1]):
                p.period = "other"
            if start > a and not _said(piece, told) and told.metric:
                lead = text[a:fs[0].end]
                p.subject = not _another(lead, told)
            out.append(p)
    return out


def _said(piece: str, told: _Told) -> set[str]:
    """The words of a part of a sentence that say what it is about."""
    for s, e, _ in reversed(_periods(piece)):
        piece = piece[:s] + " " + piece[e:]
    return {w for w in answer._stems(re.sub(r"\d\S*", " ", piece)) if len(w) > 1} - answer._FILLER - answer._SAYING - answer._GENERIC - {"s"}


def _foreign(piece: str, told: _Told) -> bool:
    """Does it say a word that neither the question nor the metric holds?"""
    known = answer._stems(told.question) | set(answer._words(told.metric))
    return any(not any(answer._alike(w, k) for k in known) for w in _said(piece, told))


def _another(piece: str, told: _Told) -> bool:
    """Does this part of a sentence give a figure for something other than the metric?"""
    clear = _plainly(piece, told)
    figures = [f for f in answer._figures(clear) if f.role in ("value", "doubt", "compared")]
    return bool(told.metric and figures) and all(answer._about_another(f, answer._blank(clear), told.metric, answer.unit_name(told.unit), figures) for f in figures)


def _of_another(p: _Placed, told: _Told) -> bool:
    return not p.subject or answer._fits(p.figure, answer.unit_name(told.unit)) is False or _another(p.piece, told)


# ---- numbers that count something else --------------------------------------------------------------------
_PARTITIVE = re.compile(r"\b(?:of|out of|among|from|in|across|over|with|on)\s(?:the |all |our |these |those )*$", re.I)
_MEASURES = {*answer._CURRENCY.values(), "percent", "basis_points", "points"}


def _counts_another(f, told: _Told) -> bool:
    """"340 accounts" when nobody asked about accounts: the figure is followed by what it counts, and that is another thing."""
    if f.unit is None or f.unit in _MEASURES or f.scale is not None or not (f.unit.endswith("s") or f.unit == "people"):
        return False                # "12 arrived late": a verb says nothing of what is counted
    noun = f.unit.rstrip("s")
    if noun in answer._FILLER | answer._SAYING:
        return False
    return not any(answer._alike(noun, w) for w in answer._stems(told.question) | set(answer._words(told.metric)) | answer._stems(told.unit or ""))


def _uncounted(text: str, told: _Told) -> str:
    """The text without the numbers that count something else, when what is left states one figure and says nothing foreign
    about it: in "of 340 people, 12 signed up" the 12 is no answer either, and in "of 340 orders, 12 parcels were late" the 340 is not."""
    figures = [f for f in answer._figures(text) if f.role in ("value", "doubt")]
    gone, left = [f for f in figures if _counts_another(f, told)], [f for f in figures if not _counts_another(f, told)]
    if not gone or len(left) != 1:
        return text
    f = left[0]
    start = max([0, *(g.end for g in gone if g.end <= f.start), *(m.end() for m in re.finditer(r"[.;!?](?=\s)|\n|,\s|\(", text[:f.start]))])
    end = min([len(text), *(g.start for g in gone if g.start >= f.end), *(f.end + m.start() for m in re.finditer(r"[.;!?](?=\s|$)|\n|,\s|\(|\)", text[f.end:]))])
    if _PARTITIVE.search(text[start:f.start]) or _foreign(text[start:f.start] + " " + text[f.end:end], told):
        return text
    for g in reversed(gone):
        text = text[:g.start] + re.sub(r"\S*\d\S*\s?", "", text[g.start:g.end], count=1).ljust(1) + text[g.end:]
    return text


# ---- one part of an answer, read by itself ------------------------------------------------------------------
def _taken(text: str, told: _Told) -> Figure:
    clear = _plainly(text, told)
    found = _bared(clear, told)
    if found.ambiguous and (fewer := _uncounted(clear, told)) != clear and (again := _bared(fewer, told)).value is not None:
        found, clear = again, fewer
    if found.value is None and found.ambiguous and _LOOSE.search(clear) and not _FOREIGN.search(clear):
        again = _bared(_uncounted(_LOOSE.sub(r"\g<1>0", clear), told), told)      # with a fourth decimal it can only be a decimal point
        if again.value is not None:
            again.other = [again.value * 1000]
            return again
    return found


def _called(metric: str | None, question: str) -> str | None:
    """The metric's name, when the person used it. An id nobody says ("nrv_01") would make every sentence look like one about something else."""
    words = [_SHORT.get(w, w) for w in re.findall(r"[a-z]+", str(metric or "").lower())]
    asked = _words(question)
    return " ".join(words) if words and all(any(w[:4] == a[:4] for a in asked) for w in words if len(w) > 2) else None


_ITS_OWN = re.compile(r"(?:^|[.;:,!?\n(])\s*(?:the\s)?$|\b(?:was|is|were|are|at|equals?)\s(?:the\s)?$", re.I)


def _held_against(text: str, start: int, end: int) -> bool:
    """Does this period own the figure an answer is compared with? "below last month's 5,000", and not "was last month's 5,000"."""
    return bool(re.match(r"'s\s(?:[$€£]\s?)?\d", text[end:], re.I)) and not _ITS_OWN.search(text[:start])


def _plainly(text: str, told: _Told) -> str:
    """The text without the words that only place it in the period asked about: left in, "last month was" is read as a comparison."""
    for start, end, token in reversed(_periods(text)):
        if _held_against(text, start, end):
            continue                    # "trailed the prior month's 5,000": what the answer is held against, whatever month that is
        if told.of(token) == "asked" and not _bare(token) and not re.search(r"\d", text[start:end]) or token in told.periods and re.match(r"last_\d", token):
            end += 2 if text[end:end + 2].lower() == "'s" else 0
            after_figure = re.search(r"\d\s$", text[:start])          # "was 3,082 last month": without a comma the word after a figure is read as what it counts
            text = text[:start - 1] + ", then" + text[end:] if after_figure else text[:start] + ("figure" if re.match(r"\s?:", text[end:]) else "then") + text[end:]         # "Last month: 5,000" is a label that names no other thing
    return text


def _bared(text: str, told: _Told) -> Figure:
    metric, unit = told.metric, told.unit
    f = answer.read(text, metric, unit)
    if not f.ambiguous:
        return Figure(f.value, f.unit, f.scale, False, f.kind)
    whole = _whole(text, metric, unit) if f.kind == "number" and len(f.candidates) > 2 else None
    return whole or Figure(None, None, None, True, f.kind)


def _rows(text: str, told: _Told) -> Figure | None:
    """The one row of a table or a list, or the row that was asked for: by its segment, else by its period. None when the text is neither."""
    f, more = answer.read(text, told.metric, told.unit), 0
    if f.kind not in ("list", "table") or not f.ambiguous:
        return None
    if not f.items and _LOOSE.search(text) and not _FOREIGN.search(text):
        text, more = _LOOSE.sub(r"\g<1>0", text), 1000
        f = answer.read(text, told.metric, told.unit)
        if not f.ambiguous:
            return Figure(f.value, f.unit, f.scale, False, f.kind, [f.value * more])
    if len(f.items) == 1:
        items = f.items
    elif told.segment:
        items = [i for i in f.items if _words(i["label"]) == _words(told.segment)]
    else:
        at = [{told.of(t) for _, _, t in _periods(i["label"])} for i in f.items]
        items = [i for i, p in zip(f.items, at) if p == {"asked"}] if all(p in ({"asked"}, {"other"}) for p in at) else []
    if len(items) == 1 and len(answer.read(text[:text.find("|")] if f.kind == "table" else "", told.metric, told.unit).candidates) == 0:
        return Figure(items[0]["value"], items[0]["unit"], None, False, f.kind, [items[0]["value"] * more] if more else [])
    return Figure(None, None, None, True, f.kind)


def _whole(text: str, metric, unit) -> Figure | None:
    """"Net revenue: first half 44, second half 56. Total: 100." The last figure is called the total, the others add up to it, and the metric is named."""
    cut = [m.start() for m in re.finditer(r"\b(?:grand |overall )?total\b", text, re.I)]
    if len(cut) != 1:
        return None
    parts, total = answer.read(text[:cut[0]], metric, unit), answer.read(text[cut[0]:], None, unit)
    named = sum(parts.candidates)
    if total.value is None or len(parts.candidates) < 2 or abs(named - total.value) > 0.005 * abs(total.value):
        return None
    lead = re.split(r"\d", text, maxsplit=1)[0] + " " + text[cut[0]:]
    if metric and not all(any(answer._alike(w, x) for x in answer._stems(lead)) for w in answer._words(metric)):
        return None
    return Figure(total.value, total.unit, total.scale, False, "number", summed=True)


def _words(text) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", str(text or "").lower()))
