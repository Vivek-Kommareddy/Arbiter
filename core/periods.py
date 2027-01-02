"""Periods as dates. A period runs from its start up to, and not including, its end.

Two questions are answered here. Which dates does a window name such as `last_quarter` mean (`window`)? And which
moments does a date condition in a statement keep (`atom`, `interval_of`)? A condition is worked out, not matched as
text: a comparison is solved for the days on which it is true, so every way of writing November gives November.

What cannot be worked out raises `CannotTell` with a reason from a closed list, or comes back as None. It is never guessed:
  - a rolling name ("last 30 days") has no agreed first day, so it has no dates;
  - a plain "last quarter" has none either when the fiscal year and the calendar year give different dates for it;
  - a fiscal year number has none unless the fiscal year is the calendar year: some organisations name it by its first
    year, others by its last.
A week starts on Monday, as in Databricks SQL.
"""
from __future__ import annotations

import re
from bisect import bisect_left
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from core import util
from core.platform import Interval

DAY = 86_400_000_000                                  # microseconds: every moment here is a whole number of them
FIRST, LAST = date(1970, 1, 1), date(2100, 1, 1)      # outside these a period counts as having no start, or no end
LO, HI = 0, (LAST - FIRST).days * DAY
ALL, NOTHING = ((LO, HI),), ()


class CannotTell(Exception):
    """The period of a condition is not known. `reason` is one word from a closed list."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class NotTime(Exception):
    """The condition is not about time at all: it is an ordinary filter."""


@dataclass(frozen=True)
class Clock:
    """The moment a statement ran, in the session's own time zone, and the first month of the fiscal year."""
    now: datetime | None = None
    fiscal: int | None = None
    scans: list = field(default_factory=list, compare=False, repr=False)      # how often this statement had to be worked out day by day

    @property
    def today(self) -> date:
        if self.now is None:
            raise CannotTell("no_clock")
        return self.now.date()


def clock(at, tz: str = "UTC", fiscal: int | None = None) -> Clock:
    try:
        return Clock(util.parse_ts(at).astimezone(ZoneInfo(tz or "UTC")).replace(tzinfo=None) if at else None, fiscal)
    except (ValueError, OSError, OverflowError, KeyError):
        return Clock(None, fiscal)


# ---- sets of moments: sorted, separate [start, end) pairs ------------------------------------------
def moment(d: date | datetime) -> int:
    d = d if isinstance(d, datetime) else datetime.combine(d, time())
    gap = d - datetime.combine(FIRST, time())
    return max(LO, min(HI, gap.days * DAY + gap.seconds * 1_000_000 + gap.microseconds))


def day_of(m: int) -> date:
    return FIRST + timedelta(days=m // DAY)


def union(a: tuple, b: tuple) -> tuple:
    out: list = []
    for lo, hi in sorted(a + b):
        if out and lo <= out[-1][1]:
            out[-1] = (out[-1][0], max(hi, out[-1][1]))
        elif lo < hi:
            out.append((lo, hi))
    return tuple(out)


def common(a: tuple, b: tuple) -> tuple:
    out, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        lo, hi = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if lo < hi:
            out.append((lo, hi))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return tuple(out)


def outside(a: tuple) -> tuple:
    edges = [LO, *(x for pair in a for x in pair), HI]
    return tuple((edges[i], edges[i + 1]) for i in range(0, len(edges), 2) if edges[i] < edges[i + 1])


def of(period: Interval) -> tuple:
    lo, hi = moment(period.start), moment(period.end)
    return ((lo, hi),) if lo < hi else NOTHING


def as_interval(s: tuple) -> Interval | None:
    """The set as one period of whole days, when it is one."""
    if len(s) != 1 or s[0][0] <= LO or s[0][1] >= HI or s[0][0] % DAY or s[0][1] % DAY:
        return None
    return Interval(day_of(s[0][0]), day_of(s[0][1]))


# ---- names of periods ------------------------------------------------------------------------------
def month_add(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    if not 1 <= y <= 9999:
        raise CannotTell("date_out_of_range")
    return d.replace(year=y, month=m + 1, day=min(d.day, monthrange(y, m + 1)[1]))


def floor(d: date, unit: str, first_month: int = 1) -> date:
    if unit == "day":
        return d
    if unit == "week":
        return d - timedelta(days=d.weekday())
    if unit == "month":
        return d.replace(day=1)
    size = {"quarter": 3, "half": 6, "year": 12}[unit]
    return month_add(d.replace(day=1), -((d.month - first_month) % size))


def step(d: date, unit: str, n: int) -> date:
    return d + timedelta(days=n * (7 if unit == "week" else 1)) if unit in ("day", "week") else month_add(d, n * {"month": 1, "quarter": 3, "half": 6, "year": 12}[unit])


UNITS = "day|week|month|quarter|half|year"
_REL = re.compile(rf"(this|current|last|previous|prior|next)_(fiscal_)?({UNITS})")
_TO_DATE = re.compile(r"(fiscal_|f)?([wmqy])td|(fiscal_)?(week|month|quarter|year)_to_date")
_ROLLING = re.compile(rf"(last|past|previous|prior|next|trailing|rolling)_\d{{1,3}}_({UNITS})s?")
_ABSOLUTE = re.compile(r"(?P<y>(?:19|20)\d\d)(?:_?(?:q(?P<q>[1-4])|h(?P<h>[12])|(?P<m>0[1-9]|1[0-2])(?:_(?P<d>\d\d))?))?"
                       r"|(?:q(?P<q2>[1-4])|h(?P<h2>[12]))_(?P<y2>(?:19|20)\d\d)|(?P<fy>fy_?(?:19|20)\d\d(?:_?q[1-4])?)")


def spell(token) -> str:
    return re.sub(r"[\s\-/_]+", "_", str(token or "").strip().lower())


def named(token) -> bool:
    """Is this one of the closed forms a period may be named by? Only such a name may be repeated from a statement."""
    t = spell(token)
    return bool(t in ("today", "yesterday", "tomorrow") or any(p.fullmatch(t) for p in (_REL, _TO_DATE, _ROLLING, _ABSOLUTE)))


def window(token: str | None, at: str | None, fiscal: int | None = None, tz: str = "UTC") -> Interval | None:
    """The dates behind a window name such as `last_quarter`, as of `at`. None when it cannot be worked out."""
    try:
        return _window(token, clock(at, tz, fiscal))
    except (CannotTell, ValueError, OverflowError):
        return None


def _window(token, ck: Clock) -> Interval | None:
    t = spell(token)
    if m := _ABSOLUTE.fullmatch(t):
        if m["fy"]:
            if ck.fiscal != 1:
                return None
            return _window(m["fy"].replace("fy_", "").replace("fy", ""), ck)
        y, q, h = int(m["y"] or m["y2"]), m["q"] or m["q2"], m["h"] or m["h2"]
        if m["d"]:
            start, unit = date(y, int(m["m"]), int(m["d"])), "day"
        elif m["m"]:
            start, unit = date(y, int(m["m"]), 1), "month"
        else:
            start, unit = (date(y, int(q) * 3 - 2, 1), "quarter") if q else (date(y, int(h) * 6 - 5, 1), "half") if h else (date(y, 1, 1), "year")
        return Interval(start, step(start, unit, 1))
    if t in ("today", "yesterday", "tomorrow"):
        start = ck.today + timedelta(days=("yesterday", "today", "tomorrow").index(t) - 1)
        return Interval(start, start + timedelta(days=1))
    to_date = _TO_DATE.fullmatch(t)
    rel = _REL.fullmatch(t)
    if not to_date and not rel:
        return None
    if to_date:
        unit = {"w": "week", "m": "month", "q": "quarter", "y": "year"}[(to_date[2] or to_date[4])[0]]
        fiscal, shift = bool(to_date[1] or to_date[3]), 0
    else:
        unit, fiscal = rel[3], bool(rel[2])
        shift = {"this": 0, "current": 0, "next": 1}.get(rel[1], -1)
    if fiscal and ck.fiscal is None:
        return None
    first = _bounds(ck.today, unit, shift, ck.fiscal if fiscal else 1, bool(to_date))
    if not fiscal and ck.fiscal and first != _bounds(ck.today, unit, shift, ck.fiscal, bool(to_date)):
        return None
    return first


def _bounds(today: date, unit: str, shift: int, first_month: int, to_date: bool) -> Interval:
    start = step(floor(today, unit, first_month), unit, shift)
    return Interval(start, today + timedelta(days=1) if to_date else step(start, unit, 1))


# ---- what a column of a statement holds --------------------------------------------------------------
_PERSONAL = re.compile(r"b(?:i?r)?th.*|birth.*|brth.*|dob|dod|born|bday|bdate|death.*|dth|dcsd|deceas.*")
_BOOKKEEPING = {"load", "loaded", "ingest", "ingested", "ingestion", "etl", "updated", "modified", "snapshot", "sync", "synced", "refreshed", "inserted"}
_KINDS = {"year": "year", "yr": "year", "fy": "year", "month": "month", "mon": "month", "mth": "month", "mnth": "month", "ym": "month", "yearmonth": "month", "yyyymm": "month",
          "quarter": "quarter", "qtr": "quarter", "week": "week", "wk": "week", "period": "period", "window": "period", "timeframe": "period",
          "ts": "ts", "at": "ts", "timestamp": "ts", "datetime": "ts", "time": "ts", "date": "date", "dt": "date", "dte": "date", "day": "date"}
_SUFFIX = {"start", "begin", "key", "sk", "id", "end", "name", "nm", "label", "no", "nbr", "num", "number", "code", "cd"}      # month_id, order_dt_sk: still the month, the date
_CALENDAR = {"cal", "calendar", "fiscal", "fisc", "reporting"}
# Events of a business whose dates may be shown. A date column that names anything else may belong to a person, so its dates stay out of every finding.
_BUSINESS = {"order", "ordered", "sale", "sales", "sold", "service", "claim", "invoice", "invoiced", "billing", "billed", "bill", "post", "posting", "posted", "transaction", "trans", "txn", "event", "booking", "booked", "revenue", "purchase",
             "ship", "shipped", "shipping", "shipment", "deliver", "delivered", "delivery", "due", "paid", "payment", "settled", "settlement", "refund", "refunded", "return", "returned", "cancel", "canceled", "cancelled", "created", "creation",
             "submission", "submitted", "closed", "approved", "received", "report", "accounting", "gl", "effective", "start", "end"}
_TIME_WORD = re.compile(r"(?:.*(?:month|year|quarter|week|period|date|yyyy|mth|qtr).*|yr|mo|mon|mnth|wk|day|days|dt|dte|ts|at|time|times|timeframe|window|prd|cycle|season|semester|term|epoch|fy|fp|fw|fisc|fiscal|cal|calendar|f?[wmqyh]td|ago|last|lst|prior|previous|prev|past|"
                        r"next|this|now|today|yesterday|current|curr|cur|recent|latest|closed|offset|rel|relative|lag|asof|as|lm|ly|lq|lw|pm|py|pq|cm|cy|cq|r12|t12m|ttm|ltm|snapshot|snap|as_of|vintage|bucket|horizon|range)")
_TIME_VALUE = re.compile(r"(?:.*(?:19|20)\d\d.*|(?:fy|cy|q|h|p|m|w|wk)[ -]?\d{1,2}|.*\b(?:day|week|month|quarter|year|period|f?ytd|mtd|f?qtd|prior|previous|current|last|this|next|today|yesterday|recent|latest|closed)\w*\b.*"
                         r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b.*|lm|ly|lq|pm|py|cm|cy)")


def event(name: str | None) -> tuple:
    """The words that say what a date column dates: ("order",) for `order_date` and for `order_ts`, nothing for `period` or
    `fiscal_month`. Two columns of one event hold the same date."""
    ws = words(name or "")
    whole = any(_KINDS.get(w) in ("year", "month", "quarter", "week", "period") for w in ws)      # `month_start` is the month; `end_date` is an event
    return tuple(w for w in ws if w not in _KINDS and w not in _CALENDAR and (w not in _SUFFIX or w in ("start", "begin", "end") and not whole))


def shown(name: str | None, stated: str | None = None) -> bool:
    """May the dates a statement compares this column with be put on the board? Only for a column that is known to date
    something the business did; the date of any other column may be a person's."""
    return set(event(name)) <= _BUSINESS or bool(stated) and event(name) == event(stated)


def timely(name: str | None, values=()) -> bool:
    """May a condition on this column be about time, though the column is not one this module can read? `is_last_month`,
    `months_ago`, `reporting_cycle`, or any column compared with "2026-11". A yes costs a clear answer, never a wrong one."""
    if personal(name or ""):
        return False
    return any(_TIME_WORD.fullmatch(w) for w in words(name or "")) or any(not isinstance(v, bool) and _TIME_VALUE.fullmatch(str(v).strip().lower()) for v in values if v is not None)


def words(name: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()) if w]


def personal(name: str) -> bool:
    """A person's own date: birth or death, in any of the usual short forms."""
    return any(_PERSONAL.fullmatch(w) for w in words(name))


def role(name: str) -> str | None:
    """What a column name says the column holds: a day, a moment, a year, a month, a quarter, a week or a period label.

    A person's birth or death date is never a reporting period."""
    ws = words(name)
    if not ws or personal(name) or ws[0] in ("is", "has", "num", "n") or (ws[0] in _KINDS and ws[1:2] == ["of"]):      # day_of_week is not a date
        return None
    while ws[-1] in _SUFFIX and len(ws) > 1:
        ws = ws[:-1]
    if ws[-1] in ("ago", "offset", "flag", "ind"):
        return None
    if ws[-1] == "range" and "time" in ws:
        return "period"
    kind = _KINDS.get(ws[-1])
    if kind == "month" and ws[-1] == "month" and len(ws) > 1 and ws[-2] == "year":
        return "month"
    return kind or ("date" if "date" in ws else None)


def fiscal_name(name: str) -> bool:
    return bool({"fiscal", "fy", "fisc"} & set(words(name)))


def family(ref, name: str) -> tuple:
    """Columns that spell one date between them (`year` and `month`) share a family; any other column is its own."""
    ws = words(name)
    if role(name) in ("year", "month", "quarter"):
        return (ref, "parts", *(w for w in ws if w not in _KINDS and w not in _SUFFIX))
    return (ref, "column", name.lower())


# ---- expressions -------------------------------------------------------------------------------------
# An expression is a tuple: ("lit", value) | ("today",) | ("now",) | ("col", ref, name) | ("fn", name, argument, ...) | ("unk", reason).
FLOORS = {"to_date", "last_day", "year", "month", "quarter", "day", "dayofweek", "weekofyear", "dayofyear", "days_between", "fmt"}
RISING = {"to_date", "to_ts", "trunc", "last_day", "year", "add"}
_NAMES = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
_WHEN = re.compile(r"(\d{4})(?:-(\d{1,2})(?:-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6})\d*)?)?)?)?)?")
_UNIT = {"yy": "year", "yyyy": "year", "mm": "month", "mon": "month", "q": "quarter", "qtr": "quarter", "dd": "day", "w": "week", "wk": "week"}


def unit_name(u) -> str:
    u = str(u or "").lower()
    u = _UNIT.get(u, u[:-1] if u.endswith("s") else u)
    if u not in ("day", "week", "month", "quarter", "year"):
        raise CannotTell("unknown_unit")
    return u


def when(text: str) -> date | datetime | None:
    """A date or a moment written as text, read the way Databricks casts it. None when it is not one."""
    m = _WHEN.fullmatch(text.strip())
    if not m:
        return None
    try:
        d = date(int(m[1]), int(m[2] or 1), int(m[3] or 1))
        return d if m[4] is None else datetime.combine(d, time(int(m[4]), int(m[5]), int(m[6] or 0), int((m[7] or "0").ljust(6, "0"))))
    except ValueError:
        return None


def columns(e) -> list[tuple]:
    if not isinstance(e, tuple) or not e:
        return []
    return [e] if e[0] == "col" else [c for x in e[1:] for c in columns(x)]


def unknown(e) -> str | None:
    """The reason some part of an expression was not understood."""
    if not isinstance(e, tuple) or not e:
        return None
    return e[1] if e[0] == "unk" else next((r for x in e[1:] if (r := unknown(x))), None)


def _day(v) -> date:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str) and (w := when(v)):
        return _day(w)
    raise CannotTell("not_a_date")


def value(e, x, ck: Clock):
    """The value of an expression when its date column holds the day `x`."""
    kind = e[0]
    if kind == "lit":
        return e[1]
    if kind == "today":
        return ck.today
    if kind == "now":
        ck.today
        return ck.now
    if kind == "col":
        return x
    if kind != "fn":
        raise CannotTell(e[1] if kind == "unk" else "unknown_function")
    name, args = e[1], e[2:]
    if name == "fmt":
        d = _day(value(args[1], x, ck))
        return "".join({"%Y": f"{d.year:04d}", "%m": f"{d.month:02d}", "%-m": str(d.month), "%d": f"{d.day:02d}", "%-d": str(d.day), "%B": _NAMES[d.month - 1].title(),
                        "%b": _NAMES[d.month - 1][:3].title()}.get(p, p) for p in re.findall(r"%-?[A-Za-z]|[^%]", args[0]))
    if name == "trunc":
        return floor(_day(value(args[1], x, ck)), args[0])
    if name == "add":
        v, n = value(args[2], x, ck), value(args[1], x, ck)
        v = when(v) if isinstance(v, str) else v
        if not isinstance(v, date) or isinstance(n, bool) or not isinstance(n, int):
            raise CannotTell("not_a_date")
        moved = step(_day(v), args[0], n)
        return datetime.combine(moved, v.time()) if isinstance(v, datetime) else moved
    vs = [value(a, x, ck) for a in args]
    if name == "to_ts":
        v = when(vs[0]) if isinstance(vs[0], str) else vs[0]
        if not isinstance(v, date):
            raise CannotTell("not_a_date")
        return v if isinstance(v, datetime) else datetime.combine(v, time())
    if name in ("+", "-", "*", "neg", "make_date"):
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in vs):
            if name in "+-" and len(vs) == 2 and isinstance(vs[0], date) and not isinstance(vs[0], datetime) and isinstance(vs[1], int):      # a date plus a number of days
                return vs[0] + timedelta(days=vs[1] if name == "+" else -vs[1])
            raise CannotTell("unknown_function")
        return -vs[0] if name == "neg" else vs[0] + vs[1] if name == "+" else vs[0] - vs[1] if name == "-" else vs[0] * vs[1] if name == "*" else date(*vs)
    if name == "days_between":
        return (_day(vs[0]) - _day(vs[1])).days
    if name not in FLOORS:
        raise CannotTell("unknown_function")
    d = _day(vs[0])
    return {"to_date": lambda: d, "year": lambda: d.year, "month": lambda: d.month, "quarter": lambda: (d.month + 2) // 3, "day": lambda: d.day,
            "last_day": lambda: d.replace(day=monthrange(d.year, d.month)[1]), "dayofweek": lambda: d.isoweekday() % 7 + 1,
            "weekofyear": lambda: d.isocalendar()[1], "dayofyear": lambda: d.timetuple().tm_yday}[name]()


def _floored(e) -> bool:
    """Does the expression give one value for a whole day, whatever the hour the column holds?"""
    if e[0] != "fn":
        return False
    return e[1] in FLOORS or e[1] == "trunc" or any(_floored(a) for a in e[2:] if isinstance(a, tuple) and columns(a))


def _coarse(e) -> bool:
    """Does the value change only at the start of a month?"""
    if e[0] == "col":
        return False
    if e[0] != "fn":
        return True
    if e[1] in ("year", "month", "quarter", "last_day") or (e[1] == "trunc" and e[2] in ("month", "quarter", "year")) or (e[1] == "fmt" and "d" not in e[2]):
        return True
    return e[1] in ("+", "-", "*", "neg", "add", "to_date", "to_ts") and all(_coarse(a) for a in e[2:] if isinstance(a, tuple))


def _rising(e) -> bool:
    """Does the value never fall as the date rises? Then the days that satisfy a comparison are found by halving."""
    if e[0] == "col":
        return True
    return e[0] == "fn" and (e[1] in RISING and not columns(e[3] if e[1] == "add" else ()) and _rising(e[-1]) or
                             e[1] == "fmt" and e[2] in ("%Y", "%Y-%m", "%Y%m", "%Y-%m-%d", "%Y%m%d", "%Y/%m", "%Y/%m/%d") and _rising(e[3]))


_TEST = {"=": lambda a, b: a == b, "<>": lambda a, b: a != b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b}


def _alike(a, b) -> tuple:
    """Two values made comparable the way the engine casts them."""
    if isinstance(a, date) or isinstance(b, date):
        a, b = (when(v) if isinstance(v, str) else v for v in (a, b))
        if not isinstance(a, date) or not isinstance(b, date):
            raise CannotTell("not_a_date")
        return tuple(v if isinstance(v, datetime) else datetime.combine(v, time()) for v in (a, b))
    if isinstance(a, bool) or isinstance(b, bool):
        raise CannotTell("not_a_date")
    if isinstance(a, str) != isinstance(b, str):
        try:
            return float(a), float(b)
        except ValueError:
            raise CannotTell("not_a_date") from None
    if type(a) not in (str, int, float) or type(b) not in (str, int, float):
        raise CannotTell("not_a_date")
    return a, b


_DAYS = range((LAST - FIRST).days)
_MONTHS = [month_add(FIRST, n) for n in range((LAST.year - FIRST.year) * 12)] + [LAST]


@lru_cache(maxsize=4096)
def _days(op: str, e: tuple, c, ck: Clock | None) -> tuple:
    """Whole days on which `e op c` is true."""
    f = lambda d: _TEST[op](*_alike(value(e, d, ck), c))  # noqa: E731
    try:
        if _rising(e):
            cut = lambda test: bisect_left(_DAYS, True, key=lambda i: not _TEST[test](*_alike(value(e, FIRST + timedelta(days=i), ck), c))) * DAY  # noqa: E731
            lt, le = cut("<"), cut("<=")
            s = {"=": (lt, le), "<": (LO, lt), "<=": (LO, le), ">": (le, HI), ">=": (lt, HI), "<>": (lt, le)}[op]
            s = (s,) if s[0] < s[1] else ()
            return outside(s) if op == "<>" else s
        edges = _MONTHS if _coarse(e) else [FIRST + timedelta(days=i) for i in _DAYS] + [LAST]
        return union((), tuple((moment(a), moment(b)) for a, b in zip(edges, edges[1:]) if f(a)))
    except (ValueError, OverflowError, TypeError):
        raise CannotTell("date_out_of_range") from None


_X = ("col", None, "")


@dataclass(frozen=True)
class Atom:
    """The moments one condition keeps, if the column holds days and if it holds moments. The two readings differ for
    `<= '2026-11-30'`: a day column keeps the 30th, a moment column loses it."""
    family: tuple
    days: tuple
    moments: tuple | None        # None: not worked out for a column of moments
    kind: str                    # date: the name says it holds days | either


def atom(op: str, a: tuple, b: tuple, ck: Clock) -> Atom:
    """One comparison between a date column (or a function of one) and a fixed value. Raises NotTime or CannotTell."""
    if columns(b) and not columns(a):
        a, b, op = b, a, {"<": ">", "<=": ">=", ">": "<", ">=": "<="}.get(op, op)
    cols = set(columns(a))
    if not cols or columns(b):
        raise NotTime
    if len(cols) > 1:
        raise CannotTell("several_time_columns") if any(role(c[2]) for c in cols) else NotTime
    col = next(iter(cols))
    kind = role(col[2])
    if personal(col[2]):
        raise NotTime
    if (why := unknown(a) or unknown(b)):
        raise CannotTell(why) if kind or _dated(a) or _dated(b) else NotTime
    if kind and _BOOKKEEPING & set(words(col[2])):      # when a row was written says nothing about the period it belongs to
        raise CannotTell("bookkeeping_date")
    try:
        c = value(b, None, ck)
    except CannotTell:
        if kind or _dated(a) or _dated(b):
            raise
        raise NotTime from None
    bare = a
    while bare[0] == "fn" and bare[1] in ("cast", "lower", "upper", "trim", "to_ts"):
        bare = bare[2]
    fam = family(col[1], col[2])
    if bare[0] != "col":
        if not _dated(a):
            raise CannotTell("unknown_function") if kind and kind != "ts" else NotTime
        if kind in ("year", "month", "quarter", "week", "period"):
            raise CannotTell("unknown_function")
        if not _rising(a) and not _coarse(a):
            ck.scans.append(op)
            if len(ck.scans) > 12:      # a real statement needs one or two of these; each takes a tenth of a second
                raise CannotTell("too_many_conditions")
        days = _days(op, a, c, ck if _clocked(a) else None)
        return Atom(fam, days, days if _floored(a) else None, "date" if kind == "date" else "either")
    if c is None or isinstance(c, bool):
        raise NotTime
    if kind in ("year", "month", "quarter", "week", "period"):
        days = _label(op, kind, col[2], c, ck)
        return Atom(fam, days, days, "date")
    at = c if isinstance(c, date) else when(c) if isinstance(c, str) and (kind or re.match(r"\d{4}-\d\d?-\d\d?", c.strip())) else None
    if kind == "date" and re.fullmatch(r"(19|20)\d\d(0[1-9]|1[0-2])\d\d", str(c)):      # a date key such as 20261101
        days = _days(op, ("fn", "fmt", "%Y%m%d", _X), str(c), None)
        return Atom(fam, days, days, "date")
    if at is None:
        if kind == "date" or (kind == "ts" and isinstance(c, str)):
            raise CannotTell("not_a_date")
        raise NotTime
    days = _days(op, _X, _day(at) if isinstance(c, str) else at, None)      # beside a day column the engine cuts text to a day
    m = moment(at)
    moments = {"<": ((LO, m),), "<=": ((LO, min(HI, m + 1)),), ">": ((min(HI, m + 1), HI),), ">=": ((m, HI),), "=": ((m, min(HI, m + 1)),)}.get(op) or outside(((m, m + 1),))
    return Atom(fam, days, tuple(p for p in moments if p[0] < p[1]), "date" if kind == "date" else "either")


def _dated(e) -> bool:
    """Is there a date function in the expression?"""
    return isinstance(e, tuple) and bool(e) and (e[0] in ("today", "now") or e[0] == "fn" and e[1] in FLOORS | {"trunc", "add", "to_ts", "make_date"} or any(_dated(x) for x in e[1:]))


def _clocked(e) -> bool:
    return isinstance(e, tuple) and bool(e) and (e[0] in ("today", "now") or any(_clocked(x) for x in e[1:]))


def _label(op: str, kind: str, name: str, c, ck: Clock) -> tuple:
    """Days kept by a condition on a column of years, months, quarters, weeks or period names."""
    fiscal = fiscal_name(name)
    if fiscal and ck.fiscal != 1:
        raise CannotTell("fiscal_calendar")
    text = str(c).strip().lower() if isinstance(c, (str, int)) else ""
    number = int(text) if re.fullmatch(r"\d{1,6}", text) else None
    same_only = op in ("=", "<>")
    if isinstance(c, date) or re.fullmatch(r"\d{4}-\d\d-\d\d( 00:00:00)?", text):
        d = _day(c)
        if kind == "period" or floor(d, kind) != d:
            raise CannotTell("unknown_period")
        return _days(op, ("fn", "trunc", kind, _X), d, None)
    if kind in ("month", "period") and (m := re.fullmatch(r"((?:19|20)\d\d)([-/]?)(0[1-9]|1[0-2])", text)):
        return _days(op, ("fn", "fmt", "%Y" + m[2] + "%m", _X), text, None)
    if kind in ("quarter", "period") and (m := re.fullmatch(r"((?:19|20)\d\d)[- ]?q([1-4])|q([1-4])[- ]?((?:19|20)\d\d)", text)):
        if m[3] and not same_only:
            raise CannotTell("unknown_period")
        return _days(op, ("fn", "trunc", "quarter", _X), date(int(m[1] or m[4]), int(m[2] or m[3]) * 3 - 2, 1), None)
    if kind in ("year", "period") and (m := re.fullmatch(r"(?:fy ?)?((?:19|20)\d\d)", text)):
        if text.startswith("fy") and ck.fiscal != 1:
            raise CannotTell("fiscal_calendar")
        return _days(op, ("fn", "year", _X), int(m[1]), None)
    if kind == "month" and same_only and (text in _NAMES or text in [n[:3] for n in _NAMES]):
        number = [n[:3] for n in _NAMES].index(text[:3]) + 1
    if kind in ("month", "period") and same_only and (m := re.fullmatch(r"([a-z]{3,9})[ -]?'?((?:19|20)\d\d)|((?:19|20)\d\d)[ -]?([a-z]{3,9})", text)):      # Nov-2026, November 2026
        spelled = m[1] or m[4]
        at = _NAMES.index(spelled) if spelled in _NAMES else [n[:3] for n in _NAMES].index(spelled) if spelled in [n[:3] for n in _NAMES] else None
        if at is not None:
            return _days(op, ("fn", "trunc", "month", _X), date(int(m[2] or m[3]), at + 1, 1), None)
    if kind == "month" and number and 1 <= number <= 12:
        return _days(op, ("fn", "month", _X), number, None)
    if kind == "quarter" and (number and 1 <= number <= 4 or same_only and re.fullmatch(r"q[1-4]", text)):
        return _days(op, ("fn", "quarter", _X), number or int(text[1]), None)
    if same_only and (_REL.fullmatch(spell(text)) or _TO_DATE.fullmatch(spell(text))) and (w := _window(text, ck)):
        return of(w) if op == "=" else outside(of(w))
    raise CannotTell("unknown_period")


def settle(atoms: list[Atom]) -> Atom:
    """Several conditions that must all hold, as one."""
    if len({a.family for a in atoms}) != 1:
        raise CannotTell("several_time_columns")
    days, moments = ALL, ALL
    for a in atoms:
        days, moments = common(days, a.days), None if moments is None or a.moments is None else common(moments, a.moments)
    return Atom(atoms[0].family, days, moments, "date" if any(a.kind == "date" for a in atoms) else "either")


def either(a: Atom, b: Atom) -> Atom:
    """Two conditions of which one must hold, as one."""
    if a.family != b.family:
        raise CannotTell("several_time_columns")
    return Atom(a.family, union(a.days, b.days), None if a.moments is None or b.moments is None else union(a.moments, b.moments), "date" if "date" in (a.kind, b.kind) else "either")


def negate(a: Atom) -> Atom:
    return Atom(a.family, outside(a.days), None if a.moments is None else outside(a.moments), a.kind)


def readings(a: Atom) -> tuple:
    """The sets a condition may stand for: one, or two when the column may hold days or moments and that matters."""
    if a.kind == "date":
        return (a.days,)
    if a.moments is None:
        raise CannotTell("date_or_timestamp")
    second = DAY - 1_000_000         # up to 23:59:59 is up to the end of the day
    moments = union((), tuple((lo, hi + DAY - hi % DAY if hi % DAY >= second else hi) for lo, hi in a.moments))
    return (a.days,) if moments == a.days else (a.days, moments)


def interval_of(predicates: list, at: str | None, tz: str = "UTC", fiscal: int | None = None) -> Interval | None:
    """The period a list of date conditions keeps when all of them must hold, as of `at`. None when it cannot be worked out.

    Each condition is SQL text (`order_date >= '2026-11-01'`)."""
    from core import sqlshape
    sets = sqlshape.moments(predicates, clock(at, tz, fiscal))
    return as_interval(sets[0]) if len(sets) == 1 else None
