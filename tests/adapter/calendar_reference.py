"""A small calendar written apart from core/periods.py, so these tests need no other part of Arbiter to be right."""
from datetime import date, timedelta

from core import util
from core.platform import Interval


def window(token, at, fiscal=None, tz="UTC"):
    if not token or fiscal not in (None, 1) or tz != "UTC":
        return None
    today = util.parse_ts(at).date() if at else util.now().date()
    unit = {"wtd": "week", "mtd": "month", "qtd": "quarter", "ytd": "year"}.get(token, token.split("_")[-1])
    if token in ("today", "yesterday"):
        start = today - timedelta(days=token == "yesterday")
        return Interval(start, start + timedelta(days=1))

    def first(day):
        return {"week": lambda: day - timedelta(days=day.weekday()), "month": lambda: day.replace(day=1),
                "quarter": lambda: date(day.year, 3 * ((day.month - 1) // 3) + 1, 1), "year": lambda: date(day.year, 1, 1)}[unit]()
    this = first(today)
    if token.endswith("td") and "_" not in token:
        return Interval(this, today + timedelta(days=1))
    if token.startswith("last_"):
        return Interval(first(this - timedelta(days=1)), this)
    if token.startswith("this_"):
        return Interval(this, first(this + timedelta(days={"week": 7, "month": 31, "quarter": 92, "year": 366}[unit])))
    return None
