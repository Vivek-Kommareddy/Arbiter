"""The figure in an answer, with its unit and scale, and whether it is clear which figure answers the question.

An answer is prose. Every number in it is found first, then what is not a figure is set aside: dates, times, quarters,
years, list markers, ids. What is left is a statement of the value, or something said around it: a count ("in 12
regions"), a change ("up 3%"), a comparison ("against 4.1M last year"), a target, a bound ("more than 5M"). One stated
value is the answer. Several are the answer only when exactly one is tied to the metric by name or by unit. Otherwise
the answer is ambiguous and has no value: a wrong guess here becomes a wrong verdict later.

A figure can also stand alone and still answer something else: "gross revenue was 5M" when net revenue was asked. So with a
metric given, the words that name the figure must not name another thing. Without a metric that cannot be seen: pass it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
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
          "t": 1e12, "tn": 1e12, "trn": 1e12, "trillion": 1e12, "trillions": 1e12, "mil": 1e6, "mill": 1e6, "mln": 1e6, "millone": 1e6, "millionen": 1e6, "milliarden": 1e9, "milliard": 1e9, "tsd": 1e3, "bln": 1e9, "mlrd": 1e9, "tausend": 1e3, "thsd": 1e3, "thou": 1e3, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "crore": 1e7, "crores": 1e7, "cr": 1e7, "mld": 1e9, "mds": 1e9, "md": 1e9, "l": 1e5, "万": 1e4, "萬": 1e4, "亿": 1e8, "億": 1e8}
_CUR = r"us\$|[$€£¥₹]|\b(?:usd|eur|gbp|jpy|inr|cad|aud|chf|sek|nok|dkk)\b"
_CUR_AFTER = r"us\$|[$€£¥₹]|(?:usd|eur|gbp|jpy|inr|cad|aud|chf|sek|nok|dkk|dollars?|euros?|pounds|yen|rupees)\b"
_ABBREVIATED = r"mio|ml?rd|bln|mill?|ml[nd]|mds?|lac|tsd|thsd|thou|tausend|mn|mm|bn|tn|trn|cr"
_CODE = r"(?:usd|eur|gbp|jpy|inr|cad|aud|chf|sek|nok|dkk)"
_MEASURED = r"(?:x|h|hrs?|hours?|mins?|minutes?|s|secs?|ms|d|days?|km|kg|[gtm]b|[kmg]wh|st|nd|rd|th)"        # written right after the digits, and no scale
_DIGITS = (r"\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\d,]*\d)|\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d+)?(?!\d)|\d{1,3}(?:\.\d{3}){2,}(?:,\d+)?(?!\d)|\d{1,3}\.\d{3},\d+(?!\d)|\d{1,3}(?:'\d{3})+(?:[.,]\d+)?(?!\d)"
           r"|\d{1,3}(?:[\u00a0 ]\d{3})+(?:[.,]\d+)?(?![\d,.]*\d)|\d+,\d{1,2}(?!\d)|\d+(?:\.\d+)?(?:e[+-]?\d+\b|\s?[x×*]\s?10(?:\^|\*\*)?\d+)?|(?<!\d)\.\d+")
_NUMBER = re.compile(rf"(?P<open>\(\s?)?(?P<sign>[-+]\s?|(?:\b(?:minus|negative)\s))?(?P<cur>(?:{_CUR})\s?)?(?P<sign2>-)?(?<![\w.,'])(?P<digits>{_DIGITS})"
                     rf"(?P<scale>\s?-?(?:thousand|million|billion|trillion|lakh|crore|milliard|millone)s?\b|\s?(?:millionen|milliarden)\b|\s?(?:{_ABBREVIATED})\b\.?|\s?[kmbt]\b|\s?[kmb](?={_CODE}\b)|(?<=\d)l\b|\s?[万萬亿億])?"
                     rf"(?P<unit>\s?(?:%|percent\b|per\scent\b|pct\b|bps\b|basis\spoints?\b|percentage\spoints?\b|pp\b|pts\b|{_CUR_AFTER}))?(?P<close>\s?\))?", re.I)
_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
# What stands behind a number, may be its scale, and is not read: letters joined to it, abbreviations of more than one meaning, a misspelt million.
_OPEN = rf"(?:[mbt]r?il+i+a?r?[dao]?[oe]?n?[es]?n?|\w*[mbtdz]il+i+(?:on|ard|arde)e?[ns]?|\w*zillions?|bio|bi|tr|kk|arabs?|kharabs?|g|l|[mg]io|tri?ls?|trln|bil|mia|tys|tis|mill?s|thous|thsnd|mega|grand(?! total)|milliers?|milj\w*|hundred|dozen|[ktm]{_CODE})"
_UNKNOWN_SCALE = re.compile(rf"(?!{_MEASURED}\b)[^\W\d_]|\s?{_OPEN}\b|\s?[十百千兆]", re.I)
# The same scale set apart from its digits: in brackets, behind another dash, on the other side of the currency. Written back beside them before anything is read.
_NAMED_SCALE = rf"(?:thousands?|millions?|billions?|trillions?|lakhs?|crores?|{_ABBREVIATED}|[kmb])"
_APART = [(re.compile(p, re.I), to) for p, to in (
    (rf"(?<=\d)\s?[\u2010\u2011–—](?={_NAMED_SCALE}\b)", " "),
    (rf"(?<=\d)\s?[(\[]\s?(?:in\s)?((?:{_CUR_AFTER})\s?)?({_NAMED_SCALE})\s?[)\]]", r" \2 \1"),
    (rf"(?<=\d)\s?({_CUR_AFTER})\s({_NAMED_SCALE})\b(?!\s?\d)", r" \2 \1"), (rf"(?<=\d)\sUS\s(?={_NAMED_SCALE}\b)", " "),
    (rf"({_CUR}|\b{_CODE}(?={_NAMED_SCALE}\s))\s?({_NAMED_SCALE})\s(\d[\d,.]*)(?<=\d)(?![\d,.]*\s?{_NAMED_SCALE}\b)", r"\1 \3 \2"))]
# A note that every figure is to be multiplied. What it was meant for nobody here can tell, so a figure without a scale of its own is open.
_MULTIPLIED = re.compile(r"(?:(?:\b(?:in|by)\s(?:units?|multiples|steps)\sof|\bunits?(?:\sof)?:?|\bdivided\sby|[x×*])\s?(?:\w{3}\s|[$€£]\s?)?1(?:[, .]?000)+|\bin\s1(?:[, .]?000)+(?:'?s\b|(?=\s?[)\]]))|(?<!\d)(?<!\d\s)[x×*]\s?10(?:(?:\^|\*\*)?\d|[²³⁴-⁹])|(?<![x×*])(?<![x×*]\s)\b10(?:\^\d|[²³⁴-⁹]))(?!\d)", re.I)
_IN_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
             "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "half": 0.5, "third": 1 / 3, "quarter": 0.25, "few": 3, "several": 5, "couple": 2, "dozen": 12, "hundred": 100}
_WORDED = re.compile(rf"(?<!\d )(?<!and )\b({'|'.join(_IN_WORDS)})[ -](?:of[ -])?(?:an?[ -])?(hundred[ -])?(thousand|million|billion|trillion|lakh|crore)s?\b", re.I)
# Numbers that are never figures, blanked before the figures are read.
_NOT_FIGURES = [re.compile(p, re.I) for p in (
    r"https?://\S+", r"\b\d{4}-\d{1,2}-\d{1,2}(?:[T ]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?", r"\b\d{1,2}/\d{1,2}/\d{2,4}\b", r"\b\d{1,2}\.\d{1,2}\.\d{4}\b", r"\b\d{4}/\d{1,2}(?:/\d{1,2})?\b",
    r"\b\d{1,2}:\d{2}(?::\d{2})?\s?(?:am|pm|utc|z)?\b", r"\b\d{1,2}\s?(?:am|pm|a\.m\.|p\.m\.)(?!\w)",
    rf"\b{_MONTH}\.?\s\d{{1,2}}(?:st|nd|rd|th)?\s?(?:-|–|to|through)\s?(?:{_MONTH}\.?\s)?\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s(?:19|20)\d\d)?\b(?![.,]?\d)",
    rf"\b{_MONTH}\.?\s\d{{1,2}}(?:st|nd|rd|th)?,?\s(?:19|20)\d\d\b(?![.,]\d)", rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s(?:of\s)?{_MONTH}\.?(?:,?\s(?:19|20)\d\d)?\b",
    rf"\b{_MONTH}\.?,?\s(?:19|20)\d\d\b(?![.,]\d)", rf"\b{_MONTH}\.?\s\d{{1,2}}(?:st|nd|rd|th)?\b(?!\s?(?:%|k\b|m\b|bn\b|million|billion|thousand)|[.,]?\d)",
    r"\b(?:19|20)\d\d[- ]?[QH]\d\b", r"\b[QH][1-4](?:[ ,/-]+(?:fy ?)?'?(?:(?:19|20)\d\d|\d\d))?\b(?![.,%]?\d)", r"\bFY ?'?\d{2,4}(?:[/-]\d{2,4})?\b", r"\b(?:19|20)\d\d-\d\d\b", r"\b(?:19|20)\d\d\s?[-–/]\s?(?:19|20)\d\d\b",
    r"\b(?:week|wk|quarter|month|day|version|release|section|step|page|figure|table|line|row|store|clinic|site|region|branch|no\.|number|icd-?|cpt|ticket|case|id|code|ward|room|suite|group|tier|level|phase|class|type)\s?#?\d+(?:\.\d+)*\b(?!\s?(?:%|percent|million|billion|thousand)|,\d)",
    r"\b\d{1,2}(?:st|nd|rd|th)\b", r"\bv\d+(?:\.\d+)*\b", r"#\d+\b", r"\[\d+\]", rf"(?<!\d[.,])\b(?=\w*\d)(?=\w*[a-z_])(?!\d+(?:[kmbtl]|{_ABBREVIATED}|[kmb]?{_CODE}|(?:thousand|million|billion|trillion|lakh|crore)s?|e[+-]?\d+|x|bps|pp|pct|{_OPEN}|[十百千兆万萬亿億]+)\b)\w+(?:[-.]\w+)*",
    r"\b\d+(?:\.\d+)?\s?%\s(?:confiden\w+|ci\b|sure|certain)", r"\bconfiden\w+(?:\s(?:level|score|interval))?(?:\s(?:is|of|was)|:)?\s\d+(?:\.\d+)?\s?%?", r"\b(?:error|status|http)(?:\s(?:code|status))?\s?:?\s?\d{3,5}\b",
    r"\b(?:returned|returns|found|matched|scanned|computed from|based on|read|used|searched|checked)\s(?:(?:only|all|about|the)\s)?[\d,]+\s(?:\w+\s){0,2}(?:rows?|records?|results?|tables?|datasets?|views?|columns?|dashboards?)\b",
    r"\b(?:after|again in|within|took|in)\s\d+(?:\.\d+)?\s?(?:s|ms|sec(?:ond)?s?|min(?:ute)?s?)\b", r"\b\d+\s(?:days?|weeks?|months?|quarters?|years?)\sof\s(?:data|history|records)\b", r"\bas of (?:19|20)\d\d\b")]
_AN_ID = next(p for p in _NOT_FIGURES if "(?=\\w*[a-z_])" in p.pattern)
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
# A figure that belongs to something else: to another period or a plan ("below last year's $2.7M"), or to what the answer is measured against ("short of $2.7M", "twice").
_PLANS = r"(?:target|goal|budget|forecast|plan|quota|benchmark|guidance|estimate)"
_OWNER = rf"(?:the\s)?(?:(?:(?:last|prior|previous|preceding|past|same|that)\s(?:\w+\s)?(?:year|month|quarter|week|period|day)|{_MONTH}|{_PLANS}|year|month|quarter|week|yesterday)|\x00+)(?:'s|s')"
_OWNED = re.compile(rf"\w\W+{_OWNER}\s(?:\w+\s){{0,2}}(?:of\s)?(?:about\s|around\s|roughly\s)?$", re.I)
_MEASURED_BY = re.compile(r"\b(?:short of|shy of|ahead of|behind|half of|twice|double|triple|times|as (?:high|low|much|many|good|large|big|strong|weak) as|beat(?:s|ing)?|trail(?:s|ed|ing)?|lag(?:s|ged|ging)?|miss(?:ed|es|ing)?|surpass(?:ed|es|ing)?"
                          r"|outperform(?:ed|s|ing)?|undershot|overshot|outdid|(?:not|n't|never|fail(?:ed|s)? to|short to) (?:quite )?(?:reach|hit|meet|match|make|get to|g[eo]t (?:past|above|beyond))|within \S{1,12} of|from (?:a|its|the|our) (?:record )?(?:high|low|peak) of)\s(?:the\s|a\s|about\s|around\s|roughly\s)?$", re.I)
_LOST_COUNT = re.compile(r"\bmiss(?:ed|es|ing)?\s$", re.I)          # "we missed 41 deliveries" counts them. "We missed 1,200" is a mark that was not reached
_BEYOND = re.compile(rf"^\s(?:under|over|beneath|beyond|past|on|from|off)\s(?:{_OWNER}|(?:the\s|its\s|our\s)?(?:{_PLANS}\b|(?:[$€£]\s?\d|\d[\d,.]*\s?\w*\s{_PLANS}\b)))", re.I)
_ON_IDIOM = re.compile(rf"^\s(?:on|from(?!\s(?:the\s|its\s|our\s)?{_PLANS}))\s(?:the\s|its\s|our\s)?[a-z]", re.I)      # "on budget", "from March's orders": how it went or where it came from, unless a figure stands there
_TO_ANOTHER = re.compile(rf"^\s(?:from|on|vs\.?|versus|against|to|compared (?:to|with)|relative to)\s(?:the\s|its\s|our\s)?(?:{_PLANS}|{_MONTH}|\x00|(?:last|prior|previous)\s\w+)", re.I)
_TARGET = re.compile(r"\b(?:target|goal|budget|budgeted|forecast|plan|planned|threshold|benchmark|limit|quota|industry average|estimate)(?:\s(?:of|is|was|at|figure of|for the \w+(?: of| is| was)?)|:)?\s(?:about\s|around\s)?$", re.I)
_BOUND = re.compile(r"\b(?:more than|less than|fewer than|greater than|over|under|above|below|at least|at most|up to|no more than|no less than|exceeds?|exceeded|well over|just over|just under|nearly|almost)\s?$|[<>≥≤]=?\s?$", re.I)
_PART = re.compile(r"\b(?:of which|including|excluding|with|plus|minus|incl\.|contributed|accounts? for|accounted for|share of|makes? up|made up)\s(?:about\s|around\s|the\s)?$", re.I)
_LINK = re.compile(r"(?:\b(?:was|is|were|are|be|been|being|equals?|total(?:l?ed|s)?|totall?ing|came to|came in at|comes to|reached|stood at|stands at|hit|amount(?:s|ed) to|to|at|of|just|exactly|about|around|roughly|approximately|approx\.?|circa|some|currently|now|only|a total of)|[:=~≈|])\s?$", re.I)
_RANGE = re.compile(r"^\s?(?:-|–|—|\bto\b|\band\b)\s?$", re.I)
_HEADER = re.compile(rf"(?:\bin|\(|,)\s?(?:(?:{_CUR})\s?)?(?:in\s)?(thousands|millions|billions|trillions|lakhs|crores|mn|bn|tn|[kmb](?=\)))(?:\sof)?(?:\s(?:{_CUR_AFTER}))?|\bin\s(?:{_CUR})\s?(million|billion|thousand|trillion|mn|bn|m|k)\b", re.I)
_NEGATIVE_NOUN = re.compile(r"\b(?:net income|profit|margin|variance|balance|cash flow|cashflow|earnings|ebitda|result|growth|difference|loss|change|was|is|were|:)\s*$", re.I)
_IN_THOUSANDS = re.compile(rf"(?<![\d,.])(?P<open>\()?\s?(?:in\s)?(?P<cur>{_CUR})?\s?'?000(?P<s>'?s)?(?(open)\s?\)|(?(s)\b|(?!)))", re.I)      # ($000s), ($'000), (000), in 000s
_BESIDE = re.compile(rf"\b({_CUR_AFTER})\s(thousands|millions|billions)\b", re.I)            # amounts in USD thousands
_TARGET_AFTER = re.compile(r"^\s(?:(?:\w+\s)?(?:target|goal|budget|forecast|quota|threshold|benchmark|plan)|(?:that\s)?(?:we|they|it)\s(?:had\s)?(?:been\s)?(?:planned|budgeted|expected|forecast|hoped for|aimed for)|(?:was |had been )?(?:planned|budgeted|expected|hoped for))\b", re.I)
_AWAY_AFTER = re.compile(r"^\s(?:short|shy|ahead|behind|away|off)\b", re.I)
_SIGNED = {"income", "profit", "margin", "earning", "ebitda", "ebit", "cash", "balance", "variance", "result", "surplus", "contribution"}
_LOSS = r"(?:loss|losses|deficit|shortfall)\b(?!\s(?:ratio|rate))"
_PER = re.compile(r"^\s?(?:/\s?|(?:per|each|every|an?)\s)(?:\w+)", re.I)
_BEST = re.compile(r"\b(?:top|largest|biggest|highest|best|worst|lowest|smallest|leading|led|maximum|minimum|peak)\b", re.I)
_TOP_FEW = re.compile(r"\b(?:for|of|among|in|across|from)\s(?:the\s|our\s)?(?:top|largest|biggest|best|bottom|smallest|leading|first)\s\x00?\d", re.I)
_NOT_ACTUAL = re.compile(r"(?<!\bas )\b(?:budget(?:ed)?|forecast(?:ed)?|project(?:ed|ion)|planned|target(?:ed)?|expected)\b", re.I)
_MOVED = re.compile(r"\b(?:lost|gained|added|removed)\s(?:about\s|around\s|roughly\s|some\s)?$", re.I)
_NOT_THERE = re.compile(r"\b(?:could ?n[o']t|can ?n[o']t|unable to|did ?n[o']t|do ?n[o']t|does ?n[o']t|no|not) (?:\w+ )?(?:find|have|see|locate|access|available|data|answer)\b|\bunavailable\b|\bis ?n't available\b", re.I)
_CORRECTED = re.compile(r"\b(?:correction|corrected|corrigendum|sorry|apologies|scratch that|i mean|i meant|should read)\b", re.I)
_OR = re.compile(r"^[^\w]*(?:or|otherwise|alternatively)\b|(?:^|[\s,)])(?:or|/)\s?$", re.I)
_PLACE = re.compile(r"\b(?:in|for|at|from|during|within|by|across|with|over|among|since|through|until|as of|based on|according to|using)\b.*?(?=\b(?:was|is|were|are|came|comes|totall?ed|reached|hit|stood|amounted)\b|[:=]|$)", re.I | re.S)
_TRANSLATED = {"umsatz": "revenue", "nettoumsatz": "net revenue", "ingreso": "revenue", "revenu": "revenue", "ricavi": "revenue", "receita": "revenue"}
_SAYING = {w.rstrip("s") for w in ("here answer result figure value amount number sum report reported certified show shows showed calculated computed found find see get got give gives given took take lasted yes sure ok okay hi hello thanks thank result results asked question query latest most recent "
           "earned earn generated generate brought bring ran run averaged spent spend paid out patient inpatient member people customer organisation organization company business hospital "
           "please note actual final exact officially together combined altogether all-in grand overall those these they their he she has have had do does did not usd eur gbp dollar euro made make makes say says said per every each would should can could will may might").split()}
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
    if m := re.fullmatch(r"(\d+(?:\.\d+)?)\s?[x×*]\s?10(?:\^|\*\*)?(\d+)", t):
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
    head, noted = _HEADER.search(clean), _MULTIPLIED.search(text)
    continental = re.search(r"\d\.\d{3},\d|\d,\d{1,2}(?!\d)|\d\.\d{3}\.\d{3}", clean) is not None
    for m in _NUMBER.finditer(clean):
        raw = m["digits"]
        value, doubt = _number(raw)
        cur, scale, unit = (m["cur"] or "").strip().lower(), (m["scale"] or "").strip(" -.\u00a0\t\r\n").lower(), re.sub(r"\s+", " ", (m["unit"] or "").strip().lower())
        after = clean[m.end():]
        money = _CURRENCY.get(cur) or _CURRENCY.get(unit)
        before = clean[:m.start()]
        if not money and (named := re.search(rf"\bin ({_CUR_AFTER})[^.\d]*$", before, re.I)):
            money = _CURRENCY.get(named[1].lower())
        if not money and head and (c := re.search(_CUR_AFTER, head[0], re.I)):
            money = _CURRENCY.get(c[0].lower())
        if cur == "$" and _CURRENCY.get(unit) in ("cad", "aud"):
            money = _CURRENCY[unit]
        spaced = bool(m["scale"]) and m["scale"][0] == " "
        if scale in ("m", "mm", "t", "b", "k") and not money and (spaced and m["scale"].strip().islower() or scale == "mm"):
            doubt = True        # "5 m" may be metres
        if scale == "cr" and money != "inr" or scale == "mil" and (continental or not money and "." not in raw):
            doubt = True        # "CR" may be a credit, and a Spanish "mil" is a thousand
        if scale in ("md", "mds") and not money and "." not in raw and "," not in raw:
            doubt = True        # 12 MDs are doctors
        if re.match(r"\s?[x×*]\s?10[⁰¹²³⁴-⁹]|\s(?:and an?|&) (?:half|quarter|third)\b|\s?[½¼¾⅓⅔]", after, re.I):
            doubt = True        # 2 and a half million
        if scale == "l" and money != "inr" or not scale and _UNKNOWN_SCALE.match(after):
            doubt = True        # 12L is twelve lakh or twelve litres, and nobody here knows what 5.2kk, 2 arab or 5.2 zillion come to
        if re.search(r"\d\s(?:dozen|hundred)\s$", before, re.I):
            doubt = True
        if scale and re.match(r"-[a-z]", after, re.I):
            doubt = True        # 412 million-dollar accounts
        factor = _SCALE.get(scale.rstrip("s") if scale.rstrip("s") in _SCALE else scale) if scale else None
        kind = "percent" if unit in ("%", "percent", "per cent", "pct") else "basis_points" if unit in ("bps", "basis point", "basis points") else "points" if unit in ("pp", "pts", "percentage point", "percentage points") else money
        if factor is None and head and kind not in ("percent", "basis_points", "points"):
            factor = _SCALE.get((head[1] or head[2]).lower())
            doubt = doubt or value >= 1e6       # "in millions: 13,020,000" contradicts itself
        if re.fullmatch(r"[1-9]\d{0,2}\.\d{3}", raw) and kind != "percent" and not factor and (continental or kind == "eur" or _dimension(after)):
            doubt = True                        # 1.234 is one thousand or one and a bit
        if re.fullmatch(r"[1-9]\d{0,2}\.\d{3}", raw) and kind not in ("percent", "basis_points", "points") and (money and not factor or factor and (raw.endswith("0") or factor == 1e3)):
            doubt = True                        # $1.234, 4.200 thousand
        if re.fullmatch(r"\d+,\d{1,2}", raw) and not factor and cur in ("$", "us$", "usd", "£", "gbp"):
            doubt = True                        # $12,34: a digit is missing, or the comma is a point
        if value == float("inf"):
            doubt = True
        if continental and re.fullmatch(r"\d{1,3}(,\d{3})", raw):
            doubt = True
        if " " in raw and re.search(r"\b(?:top|region|ward|group|plan|the|last|in)\s$", before, re.I):
            doubt = True
        sign = -1 if m["sign2"] or (m["sign"] or "").strip().lower() in ("-", "minus", "negative") else 1
        if (m["sign"] or "").strip() == "-" and not m["cur"] and before[-1:].isalnum():      # "Q3-12" and "north-12" are not negative
            sign = 1
        f = _Figure(m.start(), m.end(), sign * float(Decimal(repr(value)) * Decimal(factor or 1)) if value < 1e300 else 0.0, kind, factor, raw, exact=len(re.sub(r"\D", "", raw).strip("0")))
        if m["open"] and m["close"] and sign == 1 and kind != "percent":
            if _NEGATIVE_NOUN.search(before) or (not before.strip(" \x00.,:-") and money):
                f.value = -f.value
            elif re.match(r"\s?(?:loss|deficit)\b", after, re.I):
                f.value = -f.value
            elif not out:
                doubt = True
            else:
                f.role = "restated"
        if doubt or noted and not factor and kind not in ("percent", "basis_points", "points") or re.match(r"[.,']\d", clean[m.end("digits"):]) or re.search(r"\d[.,']$", before):
            f.role = "doubt"
        if kind is None and (word := _PLURAL.match(after)) and not re.match(r"\s?(?:in|for|on|at|and|or|of|to|from|with|was|is|as|by|than|which|this|last|the|during|per|total|over|across|versus|compared|after|before|when|out|active|not|but|between|until|through|since|including|excluding|incl|excl|if|because|while|though|so|due|each|every|against|above|below|short|ahead|behind|off|again|now|already|only|here|there|instead|actually|really|today|yesterday|please|though|right|not)\b", after, re.I):
            f.unit = word[1].lower() if re.fullmatch(r"[a-z]+", word[1], re.I) else None
        out.append(f)
    spelled = [_Figure(m.start(), m.end(), _IN_WORDS[m[1].lower()] * (100 if m[2] else 1) * _SCALE[m[3].lower()], None, _SCALE[m[3].lower()], m[0]) for m in _WORDED.finditer(clean)]
    out = _roles(clean, sorted(out + spelled, key=lambda f: f.start) if spelled else out)
    for f in spelled:
        if f.role == "value":
            f.role = "doubt"                    # "half a million" is a figure, and how exact it is meant nobody can say
    return out


def scales_named(text: str | None) -> int:
    """How many times a text speaks of thousands, millions or the like, in any form this module knows of, read or not."""
    return len(re.findall(rf"(?<![^\W\d_])(?:{_OPEN}|{_CODE}(?:k|[mb]n?)|{_ABBREVIATED}|thousands?|millions?|billions?|trillions?|lakhs?|crores?|milliards?|milliarden|millionen|[kmbt])(?![^\W\d_])|(?<!\d)'?000'?s?\b|{_MULTIPLIED.pattern}|[×x*]\s?10\^?\d|\d\.?\d*e[+-]?\d|[十百千兆万萬亿億]",
                          str(text or "").translate(_SPACES), re.I))


_ORDINARY = {w.rstrip("s") for w in ("metric measure status complete completed looking low high lower higher up down increase decrease rise fall smaller larger on you part all per cent percent branch here this these there requested specified selected given today yesterday "
             "north south east west region segment rounded").split()}
_ON_UNITS = re.compile(r"\b(?:amounts?|values?|figures?|numbers?|units?|currency|money|scaled?|express\w*|stated?|shown|displayed|reported|denominat\w*|divid\w*|multipl\w*|times|rounded)\b|[()\[\]‰]|\b(?:in|as)\s\S+\s*$|^\s*\S+(?:\s\S+)?\s*$", re.I)


def says_no_more(text: str | None, known: tuple = ()) -> bool:
    """Is the answer one figure among words that are all accounted for, so that no scale hides in one this module has never heard of?

    `known`: the metric and the segment, in words or as ids. A sentence beside the one with the figure may speak of other things, but not of
    amounts, units or anything in brackets."""
    text = re.sub(r"\*\*|__(?=\S)|(?<=\S)__|`", "", str(text or "")[:MAX_CHARS]).translate(_SPACES)
    words = lambda t: {w.rstrip("s") for w in re.findall(r"[^\W_]+", t.lower())}  # noqa: E731
    allowed = _FILLER | _SAYING | _GENERIC | _ORDINARY | set(_CURRENCY) | {w.rstrip("s") for w in _SCALE if len(w) > 1} | words(" ".join(str(k) for k in known if k))
    gone = lambda m: " " * len(m[0])  # noqa: E731
    figures = _figures(text)
    of = {f.start: m.end() for f in figures if f.scale is None and "." not in f.raw and (m := re.match(rf"\s?{_DIMENSION}\b", text[f.end:], re.I))}        # 340 accounts
    stated = [f for f in figures if f.role in ("value", "doubt", "restated", "compared") and f.start not in of]
    if len(stated) != 1:
        return False
    rest = text
    for f in figures:
        end = f.end + of.get(f.start, 0)
        rest = rest[:f.start] + ("\x01" if f in stated else " ") * (end - f.start) + rest[end:]
    for p in _NOT_FIGURES:
        if p is not _AN_ID:
            rest = p.sub(gone, rest)
    rest = re.sub(r"\b(?:19|20)\d\d\b", gone, rest)
    return all(words(s.replace("\x01", " ")) <= allowed or "\x01" not in s and not _ON_UNITS.search(s) for s in re.split(r"[.!?;](?:\s|$)", rest))


def _dimension(after: str) -> bool:
    return bool(re.match(r"\s?(?:patients|claims|members|orders|customers|users|visits|fills|encounters|units|employees|accounts)\b", after, re.I))


def _apart(text: str, f: _Figure, after: list[_Figure], said: str) -> bool:
    """Is this figure a distance from the one beside it? "$0.3M under last year's $2.7M" is. "$2.4M on budget", "$2.4M from March's orders" and
    "$2.4M over the year's 12 months" are not: no figure of the same kind stands there."""
    near = next((g for g in after if re.fullmatch(r"(?:[a-z']+\s){0,2}", text[f.end + len(said):g.start].lstrip(), re.I) or g.start < f.end + len(said)), None)
    if near is None:
        return not _ON_IDIOM.match(said)
    return f.unit in ("percent", "basis_points", near.unit) or near.unit is None and near.scale is not None


def _roles(text: str, figures: list[_Figure]) -> list[_Figure]:
    """Say of each number whether it states the value or something around it."""
    for i, f in enumerate(figures):
        before, after = text[max(0, f.start - 60):f.start], text[f.end:f.end + 40]
        before = re.split(r"[.;!?\n](?:\s|$)", before)[-1]
        if f.role in ("doubt", "restated"):
            continue
        plain = f.unit is None or f.unit not in ("percent", "basis_points", "points", *_CURRENCY.values())
        if "?" in re.split(r"[.!\n](?:\s|$)|(?<=\?)|[,;–—-]\s+(?=(?:shall|would|do|want|should|can|could|may|need|which|what|how|or do|or would)\b)", text[f.end:], flags=re.I)[0]:
            f.role = "asked"          # "was it 4.2M?" asks; "it was 4.2M, shall I plot it?" does not
        elif _YEARISH.fullmatch(f.raw) and f.scale is None and plain:
            f.role = "year" if _TEMPORAL.search(before) and not re.search(r"\bto\s$", before) or (not before.strip(" \x00") and re.match(r"\s?(?::|-|[a-z]+ (?:was|were|is))", after, re.I)) else "doubt"
        elif plain and f.scale is None and i and re.search(r"\((?:[^()]*,)?\s?$", text[max(0, f.start - 40):f.start + (text[f.start] == "(")]) and re.match(rf"\s?{_DIMENSION}\s?[,)]", after, re.I):
            f.role = "count"          # 13,020,000 (3 regions)
        elif plain and f.scale is None and (_TOP.search(before) or re.match(r"-(?:day|week|month|year|hour|minute|point|bed|page)s?\b", after, re.I) or ("." not in f.raw and re.match(rf"\s?{_DIMENSION}\b", after, re.I) and _COUNT_BEFORE.search(before))):
            f.role = "count"
        elif re.match(r"\s?(?:-|to)\s?point (?:scale|likert)|\s?(?:seconds?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?) (?:ago|old|later|earlier)\b", after, re.I):
            f.role = "count"
        elif _CHANGE_AFTER.match(after) or _CHANGE_BEFORE.search(before) or f.unit == "points":
            f.role = "change"
        elif re.search(r"(?<!\w)\+\s?$", before) or (f.unit == "percent" and re.search(r"\($", before) and i):
            f.role = "change" if not re.search(r"\($", before) else "part"
        elif re.search(r"(?:±|\+/-?|\+-)\s?$", before) or _AWAY_AFTER.match(after) or (m := _BEYOND.match(after)) and _apart(text, f, figures[i + 1:i + 2], m[0]):
            f.role = "change"
        elif (f.raw[:1] in "+-" or re.match(r"\(?\s?(?:[+-]|minus\b|plus\b|negative\b)", text[f.start:f.end], re.I) or re.search(r"\b(?:plus|minus)\s$", before, re.I)) and _TO_ANOTHER.match(after) \
                and any(re.search(r"\b(?:at|to)\s$", text[max(0, g.start - 4):g.start], re.I) and (f.unit == "percent" or g.unit == f.unit) for g in figures[i + 1:]):
            f.role = "change"         # "minus $0.2M from plan, at $2.4M"
        elif plain and f.unit is None and f.scale is None and i and _LOST_COUNT.search(before):
            f.role = "doubt"          # "of 900 deliveries we missed 41": a count of what was missed, or a mark that was not reached
        elif _COMPARED.search(before) or _OWNED.search(before) or _MEASURED_BY.search(before) and not (plain and f.unit and _LOST_COUNT.search(before)) or (any(g.role == "value" for g in figures[:i]) and _EARLIER.search(before)):
            f.role = "compared"
        elif _TARGET.search(before) or _TARGET_AFTER.match(after) and re.search(r"\b(?:the|an?|its|our|their|of)\s$", before, re.I):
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
        if gap.strip() == "" and text[b.start] == "(" and b.unit == "percent" and a.unit in (None, "percent") and a.role == "value" and 0 < a.value <= 1 and abs(a.value * 100 - b.value) < 0.06:
            a.role, b.role = "restated", "value"       # 0.084 (8.4%)
        if a.unit not in ("percent", *_CURRENCY.values()) and (re.fullmatch(r"\sin\s", gap, re.I) and abs(a.value) <= b.value or re.fullmatch(r"\sper\s", gap, re.I)) and not re.match(rf"\s?{_DIMENSION}\b", text[b.end:], re.I):
            a.role = b.role = "doubt"                  # 1 in 12, 8.4 per 100
        if a.unit and b.unit and a.unit.rstrip("s") in _TIME_UNITS and b.unit.rstrip("s") in _TIME_UNITS and re.fullmatch(r"\s?\w+,?(?: and)?\s?", gap, re.I):
            a.role = b.role = "doubt"       # "4 days and 14 hours" is one figure in two units
        if a.role in ("value", "doubt", "bound") and _RANGE.match(gap) and gap.strip() and not (gap.strip().lower() == "to" and re.search(r"\bfrom\s(?:about\s)?$", text[max(0, a.start - 12):a.start], re.I)):
            if gap.strip().lower() != "and" or re.search(r"\bbetween\s?$", text[max(0, a.start - 10):a.start], re.I):
                a.role = b.role = "doubt"
    return [f for f in figures if f.role != "year"]


def _close(a: _Figure, b: _Figure) -> bool:
    """Two statements of one value: "13,020,000 (13.02 million)". Amounts in two currencies are never one amount: €4.6M is not $5M said more exactly."""
    if a.unit != b.unit and {a.unit, b.unit} <= set(_CURRENCY.values()):
        return False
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
    return [w.rstrip("s") for w in re.findall(r"[a-z]+", (metric or "").lower().replace("_", " ")) if len(w) > 2]      # without the s of a plural, as every word it is held against: "loss" is "lo" on both sides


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
    label = re.search(r"(?:^|[.;\n])\s*([^\W\d_][^\W\d_ ]*(?: [^\W\d_ ]+)*):\s*$", text[:f.start], re.I)
    return bool(label and f.unit is None and unit not in (None, "plain") and _words(metric)
                and _stems(label[1]).isdisjoint([*_words(metric), "total", "figure", "result", "answer", "value", "amount", "sum"]))


def _stems(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[^\W\d_]+", text.lower()):
        w = w.rstrip("s")
        out |= set(_TRANSLATED.get(w, w).split())
    return out


def _alike(a: str, b: str) -> bool:
    """One word in two forms: denied and denial, readmitted and readmission."""
    if a == b:
        return True
    n = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return n >= 4 and n >= min(len(a), len(b)) - 3


def _about_another(f: _Figure, text: str, metric: str, unit: str | None, others: list[_Figure]) -> bool:
    """Do the words that name this figure name something other than the metric? They are those before it in its part of the
    sentence, without where and when, and those right after it. A word that is neither the metric's nor filler counts only
    while a word of the metric's own is missing: "net revenue of the north" is net revenue, "gross revenue" is not."""
    words = _words(metric)
    own = [w for w in words if w not in _GENERIC] or words
    if not own:
        return False
    start = max([g.end for g in others if g.end <= f.start] + [m.end() for m in re.finditer(r"[.;!?](?=\s)|\n|\x00(?=\d)", text[:f.start])] + [0])
    before = text[start:f.start]
    if start and any(g.end == start for g in others):
        before = re.sub(r"^\s?[^\W\d_]+", "", before)      # what the figure before this one counts: "2 points to 8.4%"
    after = re.split(r"[.,;:!?\n(\d\x00]|\b(?:out of|in|for|during|last|this|compared|versus|vs|and|but|from|at|on|to|which|while|as)\b", text[f.end:f.end + 60], maxsplit=1)[0]
    parts = [p for p in re.split(r",\s|\b(?:and|but|while|whereas)\b", before) if _stems(_PLACE.sub(" ", p)) - _FILLER - _SAYING] or [before]
    near = _stems(re.sub(rf"\b{_DIMENSION}\b", " ", _PLACE.sub(" ", parts[-1]), flags=re.I)) | _stems(re.sub(r"^\s?(?:/|per)\s?\w+", " ", after))
    has = lambda w, said: any(_alike(w, x) for x in said)  # noqa: E731
    called = metric.replace("_", " ")
    if any(p.search(before) and not p.search(called) for p in (_BEST, _NOT_ACTUAL, _MOVED)) or _TOP_FEW.search(re.split(r"[.;!?\n]\s", text[:f.start])[-1]):
        return True                     # the best region, the plan, what was won or lost: not the metric itself
    if re.search(r"\bmedian\b", near_text := before + after, re.I) and not re.search(r"\bmedian\b", called, re.I) or re.search(r"\btotal\b", near_text, re.I) and re.search(r"\b(?:per|average|mean|median)\b", called, re.I) and not re.search(r"\bper\b", near_text, re.I):
        return True                     # a median is no average, and a total is neither
    rate = {"per", "average", "mean", "median", "each", "daily", "weekly", "monthly", "hourly"}
    if unit not in ("percent", "basis_points") and not rate & set(re.findall(r"[a-z]+", metric.lower().replace("_", " "))) and (_PER.match(text[f.end:]) or re.search(r"\b(?:per|average|mean|median|on average)\b", before + after, re.I)):
        return True
    if "".join(w[0] for w in re.findall(r"[a-z]+", metric.lower().replace("_", " "))) in re.findall(r"[a-z]+", before.lower()):
        return False                    # ALOS for average length of stay
    missing = [w for w in own if not has(w, near)]
    extra = {w for w in near if len(w) > 2 and w not in _GENERIC - {"main"} and w not in _FILLER and w not in _SAYING and not any(_alike(w, x) for x in words) and w not in ("loss", "losse", "deficit", "shortfall", "red")}
    if missing and extra:
        return True
    return bool(missing and _NOT_THERE.search(text))


def _loss(f: _Figure, text: str, metric: str | None) -> bool | None:
    """Did the answer call this figure a loss? True turns the sign, None: it did, and the metric does not say whether a loss counts against it."""
    before, after = re.split(r"[.;,!?\n]\s", text[:f.start])[-1], text[f.end:f.end + 30]
    if f.value <= 0 or not (re.search(rf"\b{_LOSS}[^\d]{{0,30}}$", before, re.I) or re.match(rf"\s?(?:net\s)?{_LOSS}|\s(?:in the red|negative)\b|-(?=\s|$|[.,)])", after, re.I)):
        return False
    return False if re.search(r"\b(?:loss|losses|deficits?|shortfalls?)\b", (metric or "").replace("_", " "), re.I) else True if set(_words(metric)) & _SIGNED else None


def _frame(f: _Figure, candidates: list[_Figure], kind: str = "number", items: list | None = None) -> AnswerFrame:
    return AnswerFrame(kind, f.value, f.unit, f.scale, [c.value for c in candidates], False, items or [])


def _pick(figures: list[_Figure], text: str, metric: str | None, unit: str | None) -> tuple[_Figure | None, list[_Figure]]:
    """The one figure that answers, or None, and everything that could."""
    stated = _merged([f for f in figures if f.role in ("value", "doubt")] + [f for f in figures if f.role == "restated"])
    if unit in _CURRENCY.values() and (same := [f for f in stated if f.unit == unit]):
        beside = lambda a, b: re.fullmatch(r"\s?\([^\w]{0,3}|\s?\([^\w]{0,3}(?:about|approx\.?|roughly)?\s?", text[a.end:b.start] + ("(" if text[b.start] == "(" else ""))  # noqa: E731
        stated = [f for f in stated if f in same or f.unit not in _CURRENCY.values() or not any(beside(*sorted((f, g), key=lambda x: x.start)) for g in same)]      # one amount in two currencies: the metric's own
    if any(f.role == "restated" for f in stated) and any(f.role == "value" for f in stated):
        stated = [f for f in stated if f.role != "restated"]      # a second figure in brackets, beside the one stated
    pool = [f for f in stated if _fits(f, unit) is not False]
    everything = pool
    if len(pool) > 1:
        tied = [f for f in pool if _tied(f, text, metric, pool)]
        pool = tied if len(tied) == 1 and all(_named(f, text, pool) for f in pool if f is not tied[0]) else pool
    if len(pool) != 1 or pool[0].role not in ("value", "restated") or pool[0].role == "restated" and len(figures) > 1 and not everything == pool or _mislabelled(pool[0], text, metric, unit):
        return None, stated or [f for f in figures if f.role != "count"]
    one = pool[0]
    rest = [f for f in everything if f is not one]
    split = re.match(r"\s?(for|in|at|among)\s[a-z]", text[one.end:], re.I)
    if any(_OR.search(text[one.end:f.start]) or _CORRECTED.search(text[one.end:f.start]) or split and re.match(rf"\s?{split[1]}\s[a-z]", text[f.end:], re.I) for f in rest if f.start > one.end) \
            or metric and _about_another(one, text, metric, unit, figures) or not metric and _NOT_THERE.search(text):
        return None, stated
    lost = _loss(one, text, metric)
    if lost is None:
        return None, stated
    return (replace(one, value=-one.value) if lost else one), stated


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
    if not text or not re.search(r"\d", text) and not _WORDED.search(text):
        return AnswerFrame(ambiguous=False if text else None)
    text = re.sub(r"\*\*|__(?=\S)|(?<=\S)__|`", "", str(text)[:MAX_CHARS]).translate(_SPACES)
    for apart, together in _APART:
        text = apart.sub(together, text)
    text = _BESIDE.sub(r"in \1 \2", _IN_THOUSANDS.sub(lambda m: " (in " + (m["cur"] + " " if m["cur"] else "") + "thousands)", text))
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


def asks_back(text: str | None) -> bool:
    """Did the answer only ask the person what they meant? One that states figures and then offers more is an answer, also
    when it is not clear which of its figures is meant."""
    if not text or not text.rstrip().endswith("?"):
        return False
    text = str(text)[:MAX_CHARS].translate(_SPACES)
    return _listed(text) is None and all(f.role in ("asked", "count") for f in _figures(text))


def _near(a: float, b: float) -> bool:
    return abs(a - b) <= 0.005 * max(abs(a), abs(b))
