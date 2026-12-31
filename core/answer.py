"""The figure in an answer, with its unit and scale, and whether it is clear which figure answers the question.

An answer is prose. Every number in it is found first, then what is not a figure is set aside: dates, times, quarters,
years, list markers, ids. What is left is a statement of the value, or something said around it: a count ("in 12
regions"), a change ("up 3%"), a comparison ("against 4.1M last year"), a target, a bound ("more than 5M"). One stated
value is the answer. Several are the answer only when exactly one is tied to the metric by name or by unit. Otherwise
the answer is ambiguous and has no value: a wrong guess here becomes a wrong verdict later.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

KINDS = ("number", "none", "list", "table")
MAX_CHARS = 20_000


@dataclass
class AnswerFrame:
    """`value` is None when nothing was stated or when it is not clear which figure is meant (`ambiguous`).

    `value` has its scale applied: "13.02 million" is 13,020,000 with scale 1,000,000. A percentage keeps its own number,
    8.4 for "8.4%", with unit `percent`. `candidates` holds every figure that could be the answer, in the same form."""
    kind: str = "none"
    value: float | None = None
    unit: str | None = None           # usd, eur, percent, basis_points, days ... None when the answer does not say
    scale: float | None = None        # 1000 for "4,200 thousand"; None when the answer names none
    candidates: list = field(default_factory=list)
    ambiguous: bool | None = None
    items: list = field(default_factory=list)      # list and table: {"label", "value", "unit"}


@dataclass
class _Figure:
    start: int
    end: int
    value: float
    unit: str | None
    scale: float | None
    raw: str
    role: str = "value"               # value, or why it is not one: count, change, compared, target, bound, part, doubt
    exact: int = 0                    # digits written, to keep the fuller of two statements of one value


_SPACES = dict.fromkeys(map(ord, "\u00a0\u202f\u2009\u2007\u2008"), "\u00a0") | dict.fromkeys(map(ord, "\u2212\u2012\ufe63\uff0d"), "-") | dict.fromkeys(map(ord, "\u2019\u02bc"), "'")
_CURRENCY = {"us$": "usd", "$": "usd", "usd": "usd", "dollar": "usd", "dollars": "usd", "€": "eur", "eur": "eur", "euro": "eur", "euros": "eur", "£": "gbp", "gbp": "gbp", "pounds": "gbp",
             "¥": "jpy", "jpy": "jpy", "yen": "jpy", "₹": "inr", "inr": "inr", "rupees": "inr", "cad": "cad", "aud": "aud", "chf": "chf", "sek": "sek", "nok": "nok", "dkk": "dkk"}
_SCALE = {"k": 1e3, "thousand": 1e3, "thousands": 1e3, "m": 1e6, "mn": 1e6, "mm": 1e6, "mio": 1e6, "mrd": 1e9, "million": 1e6, "millions": 1e6, "bn": 1e9, "b": 1e9, "billion": 1e9, "billions": 1e9,
          "t": 1e12, "tn": 1e12, "trn": 1e12, "trillion": 1e12, "trillions": 1e12, "lakh": 1e5, "lakhs": 1e5, "crore": 1e7, "crores": 1e7, "cr": 1e7}
_CUR = r"us\$|[$€£¥₹]|\b(?:usd|eur|gbp|jpy|inr|cad|aud|chf|sek|nok|dkk)\b"
_CUR_AFTER = r"us\$|[$€£¥₹]|(?:usd|eur|gbp|jpy|inr|cad|aud|chf|sek|nok|dkk|dollars?|euros?|pounds|yen|rupees)\b"
_DIGITS = (r"\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\d,]*\d)|\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d+)?(?!\d)|\d{1,3}(?:\.\d{3}){2,}(?:,\d+)?(?!\d)|\d{1,3}\.\d{3},\d+(?!\d)|\d{1,3}(?:'\d{3})+(?:[.,]\d+)?(?!\d)"
           r"|\d{1,3}(?:[\u00a0 ]\d{3})+(?:[.,]\d+)?(?![\d,.]*\d)|\d+,\d{1,2}(?!\d)|\d+(?:\.\d+)?(?:e[+-]?\d+\b|\s?[x×]\s?10\^?\d+)?|(?<!\d)\.\d+")
_NUMBER = re.compile(rf"(?P<open>\(\s?)?(?P<sign>[-+]\s?|(?:\b(?:minus|negative)\s))?(?P<cur>(?:{_CUR})\s?)?(?P<sign2>-)?(?<![\w.,'])(?P<digits>{_DIGITS})"
                     rf"(?P<scale>\s?-?(?:thousand|million|billion|trillion|lakh|crore)s?\b|\s?(?:mio|mrd)\b\.?|\s?(?:mn|mm|bn|tn|trn|cr)\b|\s?[kmbt]\b)?"
                     rf"(?P<unit>\s?(?:%|percent\b|per\scent\b|pct\b|bps\b|basis\spoints?\b|percentage\spoints?\b|pp\b|pts\b|{_CUR_AFTER}))?(?P<close>\s?\))?", re.I)
_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
# Numbers that are never figures, blanked before the figures are read.
_NOT_FIGURES = [re.compile(p, re.I) for p in (
    r"https?://\S+", r"\b\d{4}-\d{1,2}-\d{1,2}(?:[T ]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?", r"\b\d{1,2}/\d{1,2}/\d{2,4}\b", r"\b\d{1,2}\.\d{1,2}\.\d{4}\b", r"\b\d{4}/\d{1,2}(?:/\d{1,2})?\b",
    r"\b\d{1,2}:\d{2}(?::\d{2})?\s?(?:am|pm|utc|z)?\b", r"\b\d{1,2}\s?(?:am|pm|a\.m\.|p\.m\.)(?!\w)",
    rf"\b{_MONTH}\.?\s\d{{1,2}}(?:st|nd|rd|th)?\s?(?:-|–|to|through)\s?(?:{_MONTH}\.?\s)?\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s(?:19|20)\d\d)?\b(?![.,]?\d)",
    rf"\b{_MONTH}\.?\s\d{{1,2}}(?:st|nd|rd|th)?,?\s(?:19|20)\d\d\b(?![.,]\d)", rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s(?:of\s)?{_MONTH}\.?(?:,?\s(?:19|20)\d\d)?\b",
    rf"\b{_MONTH}\.?,?\s(?:19|20)\d\d\b(?![.,]\d)", rf"\b{_MONTH}\.?\s\d{{1,2}}(?:st|nd|rd|th)?\b(?!\s?(?:%|k\b|m\b|bn\b|million|billion|thousand)|[.,]?\d)",
    r"\b(?:19|20)\d\d[- ]?[QH]\d\b", r"\b[QH][1-4](?:[ ,/-]+(?:fy ?)?'?(?:(?:19|20)\d\d|\d\d))?\b(?![.,%]?\d)", r"\bFY ?'?\d{2,4}(?:[/-]\d{2,4})?\b", r"\b(?:19|20)\d\d-\d\d\b", r"\b(?:19|20)\d\d\s?[-–/]\s?(?:19|20)\d\d\b",
    r"\b(?:week|wk|quarter|month|day|version|release|section|step|page|figure|table|line|row|store|clinic|site|region|branch|no\.|number|icd-?|cpt|ticket|case|id|code|ward|room|suite|group|tier|level|phase|class|type)\s?#?\d+(?:\.\d+)*\b(?!\s?(?:%|percent|million|billion|thousand)|,\d)",
    r"\b\d{1,2}(?:st|nd|rd|th)\b", r"\bv\d+(?:\.\d+)*\b", r"#\d+\b", r"\[\d+\]", r"\b(?=\w*\d)(?=\w*[a-z_])(?!\d+(?:k|m|mn|mm|bn|b|t|tn|trn|cr|e\d+|x|bps|pp|pct|usd|eur|gbp)\b)\w+(?:[-.]\w+)*",
    r"\b(?:90|95|99)\s?%\s(?:confidence|ci\b)", r"\bas of (?:19|20)\d\d\b")]
_YEARISH = re.compile(r"(?:19|20)\d\d")
_TEMPORAL = re.compile(r"(?:\b(?:in|of|for|since|during|by|year|calendar|fiscal|through|until|till|to|from|from the|and|end of|start of|early|late|mid|vs\.?|versus|than|before|after|ytd|whole|full|full-year)|[(,/–-])\s?$", re.I)
_DIMENSION = (r"(?:\w+ )?(?:regions?|states?|countries|country|plans?|providers?|hospitals?|facilities|sites?|stores?|clinics?|months?|quarters?|weeks?|days?|years?|hours?|minutes?|rows?|records?|tables?|segments?|categories|"
              r"departments?|teams?|products?|channels?|sources?|columns?|markets?|branches|locations?|cities|warehouses?|business days?|working days?|periods?|groups?|cohorts?|accounts?|people|others)")
_COUNT_BEFORE = re.compile(r"\b(?:in|across|over|among|from|for|within|last|past|next|previous|prior|trailing|rolling|first|final|recent|all|every|each|top|bottom|the|these|those|any|per|by|covering|spanning)\s(?:\w+\s)?$", re.I)
_TOP = re.compile(r"\b(?:top|bottom|first|last|past|previous|next|trailing|rolling|rank(?:ed|s)?|number|no\.?|nearest|scale of|out of)\s?$", re.I)
_CHANGE_AFTER = re.compile(r"^\s?(?:points?\s)?(?:higher|lower|more|less|fewer|above|below|up|down|increase|decrease|growth|drop|decline|rise|fall|gain|change|jump|uplift|yoy|qoq|mom|year[- ]on|year[- ]over|month[- ]on|month[- ]over|quarter[- ]on|quarter[- ]over|better|worse|improvement|reduction)\b", re.I)
_CHANGE_VERB = r"(?:f[ae]lls?|fallen|rose|rises?|risen|up|down|(?:in|de)creas(?:e|es|ed|ing)|dropp?(?:ed|s|ing)?|declin(?:e|es|ed|ing)|gr(?:ew|own|ows|owing|owth)|gain(?:ed|s)?|jump(?:ed|s)?|climb(?:ed|s)?|slipp?(?:ed|s)?|chang(?:e|ed|es)|improv(?:ed|es|ement)|shrank|surged|plunged|widened|narrowed|moved|differ(?:s|ed|ence)?)"
_CHANGE_BEFORE = re.compile(rf"\b{_CHANGE_VERB}\s(?:\w+ly\s)?(?:(?:by|of|is|was|about|around|roughly|nearly|almost|over|some|an?|another)\s){{0,2}}$|\bby\s(?:about\s|around\s|roughly\s|nearly\s)?$|\b(?:growth|change|increase|decrease|difference|variance) (?:rate )?(?:of|is|was|:)\s?$", re.I)
_COMPARED = re.compile(r"\b(?:from|versus|vs\.?|compared (?:with|to)|against|than|relative to|up on|down on|previously|instead of|rather than|not|before that)\s(?:the\s|a\s|an\s|about\s|around\s|roughly\s)?$"
                       r"|\b(?:than|versus|vs\.?|compared (?:with|to)|against)(?:[\s\x00]+(?!was\b|is\b|were\b)[^\s\d:,;]+){1,4}[\s\x00]+$", re.I)
_EARLIER = re.compile(r"\b(?:prior|last|previous) (?:year|month|quarter|period)(?:'s)?(?: (?:was|were|of|figure of))?\s$|\b(?:year|month|quarter) (?:before|earlier)(?: (?:was|were))?\s$", re.I)      # only after another figure
_TARGET = re.compile(r"\b(?:target|goal|budget|budgeted|forecast|plan|planned|threshold|benchmark|limit|quota|industry average|estimate)(?:\s(?:of|is|was|at|figure of|for the \w+(?: of| is| was)?)|:)?\s(?:about\s|around\s)?$", re.I)
_BOUND = re.compile(r"\b(?:more than|less than|fewer than|greater than|over|under|above|below|at least|at most|up to|no more than|no less than|exceeds?|exceeded|well over|just over|just under|nearly|almost)\s?$|[<>≥≤]=?\s?$", re.I)
_PART = re.compile(r"\b(?:of which|including|excluding|with|plus|minus|incl\.|contributed|accounts? for|accounted for|share of|makes? up|made up)\s(?:about\s|around\s|the\s)?$", re.I)
_LINK = re.compile(r"(?:\b(?:was|is|were|are|be|been|being|equals?|total(?:l?ed|s)?|totall?ing|came to|came in at|comes to|reached|stood at|stands at|hit|amount(?:s|ed) to|to|at|of|just|exactly|about|around|roughly|approximately|approx\.?|circa|some|currently|now|only|a total of)|[:=~≈|])\s?$", re.I)
_RANGE = re.compile(r"^\s?(?:-|–|—|\bto\b|\band\b)\s?$", re.I)
_HEADER = re.compile(rf"(?:\bin|\(|,)\s?(?:(?:{_CUR})\s?)?(?:in\s)?(thousands|millions|billions|trillions|lakhs|crores|mn|bn|tn|[kmb](?=\)))(?:\sof)?(?:\s(?:{_CUR_AFTER}))?|\bin\s(?:{_CUR})\s?(million|billion|thousand|trillion|mn|bn|m|k)\b", re.I)
_NEGATIVE_NOUN = re.compile(r"\b(?:net income|profit|margin|variance|balance|cash flow|cashflow|earnings|ebitda|result|growth|difference|loss|change|was|is|were|:)\s*$", re.I)
_MARKER = re.compile(r"^\s*(?:[-*•–]\s+|\(?\d{1,3}[.)]\s+|#\d+\s+)", re.M)
_PLURAL = re.compile(r"^\s?([a-z]{3,})\b", re.I)
_GENERIC = {"the", "last", "this", "previous", "month", "quarter", "year", "week", "day", "for", "and", "per", "total", "figure", "value", "number", "count", "rate", "average", "main"}
_FILLER = {w.rstrip("s") for w in ("a an and or in of on at to from by with was is are were be been came come reached hit stood total totalled totaled totalling equal amounted amount about around roughly approximately approx just exactly now "
           "currently only some circa our your we it that which while but also then your here there all overall as based data using certified table according source updated q h fy ytd date until through jan feb mar apr may jun jul aug sep oct nov dec "
           "january february march april june july august september october november december monthly quarterly yearly annual annually calendar fiscal period between over across first second third fourth half later earlier before after same").split()}
_TIME_UNITS = {"day", "hour", "minute", "week", "month", "year", "second"}


def _number(text: str) -> tuple[float, bool]:
    """(value, doubtful). Doubtful: the grouping can be read two ways."""
    t = text.lower().replace("\u00a0", " ")
    if m := re.fullmatch(r"(\d+(?:\.\d+)?)\s?[x×]\s?10\^?(\d+)", t):
        return float(m[1]) * 10 ** min(int(m[2]), 30), False
    if "e" in t:
        return float(t), False
    t = t.replace("'", "").replace(" ", "")
    if re.fullmatch(r"\d{1,3}(\.\d{3})+,\d+|\d{1,3}(\.\d{3}){2,}", t):
        return float(t.replace(".", "").replace(",", ".")), False
    if re.fullmatch(r"\d+,\d{1,2}", t):
        return float(t.replace(",", ".")), False
    return float(t.replace(",", "")), False


def _blank(text: str) -> str:
    """The text with everything that is not a figure replaced by spaces, same length."""
    gone = lambda m: "\x00" * len(m[0])  # noqa: E731
    for p in _NOT_FIGURES:
        text = p.sub(gone, text)
    inline = [m for m in re.finditer(r"(?<![\w$€£¥₹%.,])(\d{1,2})[.)]\s+(?=\S)", text)]      # "1. North 4.0M 2. South ...": markers count up from one
    if len(inline) > 1:
        want, run = 1, []
        for m in inline:
            if int(m[1]) == want:
                run.append(m)
                want += 1
        if len(run) > 1:
            for m in run:
                text = text[:m.start()] + "\x00" * len(m[0]) + text[m.end():]
    return _MARKER.sub(gone, text)


def _figures(text: str) -> list[_Figure]:
    clean, out = _blank(text), []
    head = _HEADER.search(clean)
    continental = re.search(r"\d\.\d{3},\d|\d,\d{1,2}(?!\d)|\d\.\d{3}\.\d{3}", clean) is not None
    for m in _NUMBER.finditer(clean):
        raw = m["digits"]
        value, doubt = _number(raw)
        cur, scale, unit = (m["cur"] or "").strip().lower(), (m["scale"] or "").strip(" -.\u00a0").lower(), re.sub(r"\s+", " ", (m["unit"] or "").strip().lower())
        after = clean[m.end():]
        money = _CURRENCY.get(cur) or _CURRENCY.get(unit)
        before = clean[:m.start()]
        if not money and (named := re.search(rf"\bin ({_CUR_AFTER})[^.\d]*$", before, re.I)):
            money = _CURRENCY.get(named[1].lower())
        if not money and head and (c := re.search(_CUR_AFTER, head[0], re.I)):
            money = _CURRENCY.get(c[0].lower())
        spaced = bool(m["scale"]) and m["scale"][0] == " "
        if scale in ("m", "mm", "t", "b", "k") and not money and (spaced and m["scale"].strip().islower() or scale == "mm"):
            doubt = True        # "5 m" may be metres
        factor = _SCALE.get(scale.rstrip("s") if scale.rstrip("s") in _SCALE else scale) if scale else None
        kind = "percent" if unit in ("%", "percent", "per cent", "pct") else "basis_points" if unit in ("bps", "basis point", "basis points") else "points" if unit in ("pp", "pts", "percentage point", "percentage points") else money
        if factor is None and head and kind not in ("percent", "basis_points", "points"):
            factor = _SCALE.get((head[1] or head[2]).lower())
            doubt = doubt or value >= 1e6       # "in millions: 13,020,000" contradicts itself
        if re.fullmatch(r"[1-9]\d{0,2}\.\d{3}", raw) and kind != "percent" and not factor and (continental or kind == "eur" or _dimension(after)):
            doubt = True                        # 1.234 is one thousand or one and a bit
        if continental and re.fullmatch(r"\d{1,3}(,\d{3})", raw):
            doubt = True
        if " " in raw and re.search(r"\b(?:top|region|ward|group|plan|the|last|in)\s$", before, re.I):
            doubt = True
        sign = -1 if m["sign2"] or (m["sign"] or "").strip().lower() in ("-", "minus", "negative") else 1
        if (m["sign"] or "").strip() == "-" and not m["cur"] and before[-1:].isalnum():      # "Q3-12" and "north-12" are not negative
            sign = 1
        f = _Figure(m.start(), m.end(), sign * float(Decimal(repr(value)) * Decimal(factor or 1)), kind, factor, raw, exact=len(re.sub(r"\D", "", raw).strip("0")))
        if m["open"] and m["close"] and sign == 1 and kind != "percent":
            if _NEGATIVE_NOUN.search(before) or (not before.strip(" \x00.,:-") and money):
                f.value = -f.value
            elif re.match(r"\s?(?:loss|deficit)\b", after, re.I):
                f.value = -f.value
            elif not out:
                doubt = True
            else:
                f.role = "restated"
        if doubt or re.match(r"[.,']\d", clean[m.end("digits"):]) or re.search(r"\d[.,']$", before):
            f.role = "doubt"
        if kind is None and (word := _PLURAL.match(after)) and not re.match(r"\s?(?:in|for|on|at|and|or|of|to|from|with|was|is|as|by|than|which|this|last|the|during|per|total|over|across|versus|compared|after|before|when|out|active|not|but|between|until|through|since)\b", after, re.I):
            f.unit = word[1].lower() if re.fullmatch(r"[a-z]+", word[1], re.I) else None
        out.append(f)
    return _roles(clean, out)


def _dimension(after: str) -> bool:
    return bool(re.match(r"\s?(?:patients|claims|members|orders|customers|users|visits|fills|encounters|units|employees|accounts)\b", after, re.I))


def _roles(text: str, figures: list[_Figure]) -> list[_Figure]:
    """Say of each number whether it states the value or something around it."""
    for i, f in enumerate(figures):
        before, after = text[max(0, f.start - 60):f.start], text[f.end:f.end + 40]
        before = re.split(r"[.;!?\n](?:\s|$)", before)[-1]
        if f.role in ("doubt", "restated"):
            continue
        plain = f.unit is None or f.unit not in ("percent", "basis_points", "points", *_CURRENCY.values())
        if _YEARISH.fullmatch(f.raw) and f.scale is None and plain:
            f.role = "year" if _TEMPORAL.search(before) and not re.search(r"\bto\s$", before) or (not before.strip(" \x00") and re.match(r"\s?(?::|-|[a-z]+ (?:was|were|is))", after, re.I)) else "doubt"
        elif re.search(r"\?", re.split(r"[.!\n](?:\s|$)|(?<=\?)", text[f.end:])[0]):
            f.role = "asked"
        elif plain and f.scale is None and (_TOP.search(before) or re.match(r"-(?:day|week|month|year|hour|minute|point|bed|page)s?\b", after, re.I) or ("." not in f.raw and re.match(rf"\s?{_DIMENSION}\b", after, re.I) and _COUNT_BEFORE.search(before))):
            f.role = "count"
        elif re.match(r"\s?(?:-|to)\s?point (?:scale|likert)|\s?(?:seconds?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?) (?:ago|old|later|earlier)\b", after, re.I):
            f.role = "count"
        elif _CHANGE_AFTER.match(after) or _CHANGE_BEFORE.search(before) or f.unit == "points":
            f.role = "change"
        elif re.search(r"(?<!\w)\+\s?$", before) or (f.unit == "percent" and re.search(r"\($", before) and i):
            f.role = "change" if not re.search(r"\($", before) else "part"
        elif _COMPARED.search(before) or (any(g.role == "value" for g in figures[:i]) and _EARLIER.search(before)):
            f.role = "compared"
        elif _TARGET.search(before):
            f.role = "target"
        elif _BOUND.search(before):
            f.role = "bound"
        elif any(g.role == "value" for g in figures[:i]) and re.search(r"\b(?:average|median|mean) (?:of |is |was )?$", before, re.I):
            f.role = "compared"
        elif re.match(r"\s?(?:/|out of)\s?(?:5|10|100)\b(?![.,]?\d)", after, re.I) and "." in f.raw:
            f.role = "value"          # a score: 7.8 out of 10
        elif _PART.search(before) or re.match(r"\s?of (?:the|all|total|our|these|those|which|them)\b", after, re.I) and f.unit == "percent":
            f.role = "part"
        elif re.match(r"\s?(?:/|of|out of|divided by|over)\s?[\d$]", after, re.I) or re.search(r"\d\s?(?:/|of|out of|divided by)\s?$", before, re.I):
            f.role = "part"
    for a, b in zip(figures, figures[1:]):
        gap = text[a.end:b.start]
        if a.unit and b.unit and a.unit.rstrip("s") in _TIME_UNITS and b.unit.rstrip("s") in _TIME_UNITS and re.fullmatch(r"\s?\w+,?(?: and)?\s?", gap, re.I):
            a.role = b.role = "doubt"       # "4 days and 14 hours" is one figure in two units
        if a.role in ("value", "doubt", "bound") and _RANGE.match(gap) and gap.strip() and not (gap.strip().lower() == "to" and re.search(r"\bfrom\s(?:about\s)?$", text[max(0, a.start - 12):a.start], re.I)):
            if gap.strip().lower() != "and" or re.search(r"\bbetween\s?$", text[max(0, a.start - 10):a.start], re.I):
                a.role = b.role = "doubt"
    return [f for f in figures if f.role != "year"]


def _close(a: _Figure, b: _Figure) -> bool:
    """Two statements of one value: "13,020,000 (13.02 million)"."""
    if a.value == b.value:
        return a.unit == b.unit or a.unit is None or b.unit is None or not {"percent"} & {a.unit, b.unit}
    small, big = sorted((a, b), key=lambda f: f.exact)
    return small.scale is not None and {a.unit, b.unit} != {"percent", None} and a.value * b.value > 0 and abs(a.value - b.value) <= 0.5 * small.scale * 10 ** -_places(small.raw) * 1.001


def _places(raw: str) -> int:
    m = re.search(r"[.,](\d{1,2})$|\.(\d+)$", raw)
    return len(m[1] or m[2]) if m else 0


def _merged(figures: list[_Figure]) -> list[_Figure]:
    out: list[_Figure] = []
    for f in figures:
        i = next((i for i, g in enumerate(out) if _close(f, g)), None)
        if i is None:
            out.append(f)
        elif f.exact > out[i].exact:
            f.unit = f.unit or out[i].unit
            out[i] = f
        else:
            out[i].unit = out[i].unit or f.unit
    return out


def unit_name(unit: str | None) -> str | None:
    """A unit as metrics are configured ("$", "%", " days", or "" for a plain number) in the form this module gives."""
    if unit is None:
        return None
    u = unit.strip().lower()
    return "plain" if not u else "percent" if u in ("%", "percent", "pct", "percentage") else _CURRENCY.get(u) or ("basis_points" if u in ("bps", "basis points") else u)


def _fits(f: _Figure, unit: str | None) -> bool | None:
    """Does the figure carry the metric's unit? None: it carries none, so nothing speaks against it."""
    if unit is None or f.unit == unit:
        return True if unit else None
    if f.unit is None:
        return None
    if unit == "plain" and f.unit not in (*_CURRENCY.values(), "percent", "basis_points", "points"):
        return None
    if unit == "percent" and f.unit == "basis_points":
        return True
    if f.unit in _CURRENCY.values() and unit in _CURRENCY.values():
        return None                 # another currency: a figure all the same, and the unit says so
    if f.unit in _CURRENCY.values() or f.unit in ("percent", "basis_points", "points"):
        return False
    return f.unit.rstrip("s") == unit.rstrip("s") or (False if unit in _CURRENCY.values() or unit == "percent" or unit.rstrip("s") in _TIME_UNITS else None)


def _words(metric: str | None) -> list[str]:
    return [w.rstrip("s") for w in re.findall(r"[a-z]+", (metric or "").lower().replace("_", " ")) if len(w) > 2]


def _tied(f: _Figure, text: str, metric: str | None, others: list[_Figure]) -> bool:
    """Is the figure the one its clause gives for the metric? "Net revenue in March was 4.2M" ties 4.2M to net revenue."""
    words = _words(metric)
    if not words:
        return False
    start = max([g.end for g in others if g.end <= f.start] + [m.end() for m in re.finditer(r"[.;!?](?=\s)|\n", text[:f.start])] + [0])
    clause = text[start:f.start].lower()
    said = {w.rstrip("s") for w in re.findall(r"[a-z]+", clause)}
    own = [w for w in words if w not in _GENERIC] or words
    return all(w in said for w in own) and not said - set(words) - _GENERIC - _FILLER and bool(_LINK.search(clause))


def _named(f: _Figure, text: str, others: list[_Figure]) -> bool:
    """Does the words before a figure say what else it is? "north $7M" does, "and in Q2 $12.1M" does not."""
    start = max([g.end for g in others if g.end <= f.start] + [m.end() for m in re.finditer(r"[.;!?](?=\s)|\n", text[:f.start])] + [0])
    return bool({w.rstrip("s") for w in re.findall(r"[a-z]+", text[start:f.start].lower())} - _GENERIC - _FILLER)


def _mislabelled(f: _Figure, text: str, metric: str | None, unit: str | None) -> bool:
    """"Employees: 1,200" is no revenue: a bare number under a label of its own, when the metric has a unit and another name."""
    label = re.search(r"(?:^|[.;\n])\s*([a-z][a-z ]*):\s*$", text[:f.start], re.I)
    return bool(label and f.unit is None and unit not in (None, "plain") and _words(metric)
                and {w.rstrip("s") for w in re.findall(r"[a-z]+", label[1].lower())}.isdisjoint([*_words(metric), "total", "figure", "result", "answer", "value", "amount", "sum"]))


def _frame(f: _Figure, candidates: list[_Figure], kind: str = "number", items: list | None = None) -> AnswerFrame:
    return AnswerFrame(kind, f.value, f.unit, f.scale, [c.value for c in candidates], False, items or [])


def _pick(figures: list[_Figure], text: str, metric: str | None, unit: str | None) -> tuple[_Figure | None, list[_Figure]]:
    """The one figure that answers, or None, and everything that could."""
    stated = _merged([f for f in figures if f.role in ("value", "doubt")] + [f for f in figures if f.role == "restated"])
    if any(f.role == "restated" for f in stated) and any(f.role == "value" for f in stated):
        stated = [f for f in stated if f.role != "restated"]      # a second figure in brackets, beside the one stated
    pool = [f for f in stated if _fits(f, unit) is not False]
    if len(pool) > 1:
        tied = [f for f in pool if _tied(f, text, metric, pool)]
        pool = tied if len(tied) == 1 and all(_named(f, text, pool) for f in pool if f is not tied[0]) else pool
    if len(pool) == 1 and pool[0].role == "value" and not _mislabelled(pool[0], text, metric, unit):
        return pool[0], stated
    return None, stated or [f for f in figures if f.role != "count"]


def _listed(text: str) -> tuple[str, list[dict], int] | None:
    """A table or a list: (kind, items, where it starts)."""
    rows = [(m.start(), m[0]) for m in re.finditer(r"^.*\|.*$", text, re.M)]
    if len(rows) >= 3 and any(re.fullmatch(r"[\s|:\-]+", r) and "-" in r for _, r in rows):
        items = []
        for _, row in rows:
            cells = [c.strip() for c in row.strip().strip("|").split("|")]
            figs = [f for f in _figures(cells[-1]) if f.role in ("value", "doubt")] if len(cells) > 1 else []
            if len(figs) == 1 and figs[0].role == "value":
                items.append({"label": cells[0], "value": figs[0].value, "unit": figs[0].unit})
        return "table", items, rows[0][0]
    lines = [m for m in re.finditer(r"^\s*(?:[-*•]\s+|\d{1,3}[.)]\s+)(.+)$", text, re.M)]
    if len(lines) < 2:
        inline = [m for m in re.finditer(r"(?<![\w$€£¥₹%.,])(\d{1,2})[.)]\s+(.+?)(?=\s\d{1,2}[.)]\s|\s(?:grand\s)?total\b|$)", text, re.I | re.S)]
        lines = inline if [int(m[1]) for m in inline] == list(range(1, len(inline) + 1)) and len(inline) > 1 else []
    items = []
    for m in lines:
        body = m[m.lastindex]
        figs = [f for f in _figures(body) if f.role == "value"]
        if figs:
            items.append({"label": re.sub(r"[\s:–-]+$", "", body[:figs[0].start]).strip(), "value": figs[0].value, "unit": figs[0].unit})
    return ("list", items, lines[0].start()) if len(items) > 1 else None


def read(text: str | None, metric: str | None = None, unit: str | None = None) -> AnswerFrame:
    """The figure an answer states. `metric` is the metric's name in words or as an id, `unit` its unit as configured."""
    if not text or not re.search(r"\d", text):
        return AnswerFrame(ambiguous=False if text else None)
    text = re.sub(r"\*\*|__(?=\S)|(?<=\S)__|`", "", str(text)[:MAX_CHARS]).translate(_SPACES)
    unit = unit_name(unit)
    if rows := _listed(text):
        kind, items, start = rows
        total = [i for i in items if re.fullmatch(r"(?:grand |overall )?total|all|overall", i["label"].strip().lower())]
        rest = [f for f in _figures(text) if f.role == "value" and re.search(r"\b(?:grand\s|overall\s)?total\b[^\d\n]{0,25}$", text[max(0, f.start - 40):f.start], re.I)]
        head, seen = _pick(_figures(text[:start]), text[:start], metric, unit)
        if total or rest:
            f = _Figure(0, 0, total[-1]["value"], total[-1]["unit"], None, "") if total else rest[-1]
            if len({x["value"] for x in total} | {x.value for x in rest}) == 1 and (head is None or _near(head.value, f.value)):
                return _frame(f, [f], kind, items)
        elif head is not None:
            return _frame(head, [head], kind, items)
        return AnswerFrame(kind, candidates=[i["value"] for i in items], ambiguous=True, items=items)
    figures = _figures(text)
    chosen, stated = _pick(figures, _blank(text), metric, unit)
    if chosen is not None:
        return _frame(chosen, [chosen])
    return AnswerFrame("number", candidates=[f.value for f in stated], ambiguous=True) if stated else AnswerFrame(ambiguous=False)


def _near(a: float, b: float) -> bool:
    return abs(a - b) <= 0.005 * max(abs(a), abs(b))
