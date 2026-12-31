"""Periods as dates, worked out by the foundry itself. The product has its own reader; the two never share code."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

# When the question was asked. Each is a different position in the calendar, all of them past.
CLOCKS = {"mid_month": (2025, 5, 14, 15, 20), "month_start": (2025, 6, 1, 9, 10), "month_end": (2025, 7, 31, 17, 45), "quarter_start": (2025, 4, 1, 8, 5),
          "year_start": (2025, 1, 2, 10, 30), "leap_day": (2024, 2, 29, 14, 0), "after_leap": (2024, 3, 12, 11, 25), "late_year": (2024, 12, 18, 16, 40)}
WINDOWS = {  # token: how a person says it
    "last_month": "last month", "last_quarter": "last quarter", "last_year": "last year", "ytd": "year to date", "last_30_days": "in the last 30 days",
    "named_month": "in {month}", "named_quarter": "in {quarter}", "last_fiscal_quarter": "last fiscal quarter", "fiscal_ytd": "fiscal year to date"}
FISCAL = ("last_fiscal_quarter", "fiscal_ytd")
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


@dataclass(frozen=True)
class Period:
    """From `start` up to, not including, `end`. An open side is None. `unit` and `offset` are set for a whole calendar unit."""
    start: date | None
    end: date | None
    unit: str | None = None          # month | quarter | year
    offset: int = 0                  # 0 is the current one, -1 the last one
    token: str | None = None

    @property
    def whole_months(self) -> bool:
        return bool(self.start and self.end and self.start.day == 1 and self.end.day == 1)


def asked_at(clock: str) -> datetime:
    return datetime(*CLOCKS[clock], tzinfo=timezone.utc)


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    last = (date(y + (m == 11), (m + 1) % 12 + 1, 1) - timedelta(days=1)).day
    return date(y, m + 1, min(d.day, last))


STEP = {"month": 1, "quarter": 3, "year": 12}


def unit_start(d: date, unit: str) -> date:
    return d.replace(day=1, month={"month": d.month, "quarter": (d.month - 1) // 3 * 3 + 1, "year": 1}[unit])


def unit_period(d: date, unit: str, offset: int, token: str | None = None) -> Period:
    start = add_months(unit_start(d, unit), STEP[unit] * offset)
    return Period(start, add_months(start, STEP[unit]), unit, offset, token)


def fiscal_start(d: date, first_month: int) -> date:
    return date(d.year if d.month >= first_month else d.year - 1, first_month, 1)


def period(window: str, d: date, fiscal: int = 1) -> Period:
    """The dates a window means on day `d`."""
    tomorrow = d + timedelta(days=1)
    if window in ("last_month", "last_quarter", "last_year"):
        return unit_period(d, window[5:], -1, window)
    if window == "ytd":
        return Period(d.replace(month=1, day=1), tomorrow, token=window)
    if window == "last_30_days":
        return Period(d - timedelta(days=29), tomorrow, token=window)
    if window == "named_month":
        return unit_period(d, "month", -2, None)
    if window == "named_quarter":
        return unit_period(d, "quarter", -2, None)
    if window == "last_fiscal_quarter":
        begin = fiscal_start(d, fiscal)
        this = add_months(begin, ((d.year * 12 + d.month) - (begin.year * 12 + begin.month)) // 3 * 3)
        return Period(add_months(this, -3), this, token=window)
    if window == "fiscal_ytd":
        return Period(fiscal_start(d, fiscal), tomorrow, token=window)
    raise ValueError(window)


def phrase(window: str, d: date, fiscal: int = 1) -> str:
    p = period(window, d, fiscal)
    return WINDOWS[window].format(month=f"{MONTHS[p.start.month - 1]} {p.start.year}", quarter=f"Q{(p.start.month - 1) // 3 + 1} {p.start.year}")


def fiscal_label(d: date, first_month: int) -> str:
    """FY25-Q2: a fiscal year carries the name of the calendar year it ends in."""
    begin = fiscal_start(d, first_month)
    ends = begin.year if first_month == 1 else begin.year + 1
    return f"FY{ends % 100:02d}-Q{((d.year * 12 + d.month) - (begin.year * 12 + begin.month)) // 3 + 1}"


def shifted(p: Period, how: str, d: date) -> Period:
    """The wrong period a fault puts in the place of `p`."""
    days = (p.end - p.start).days
    if how == "previous":                 # one unit too far back
        if p.unit:
            return unit_period(d, p.unit, p.offset - 1)
        return Period(p.start - timedelta(days=days), p.start)
    if how == "to_date":                  # the current, unfinished one instead of the last whole one
        unit = p.unit or "month"
        return Period(unit_start(d, unit), d + timedelta(days=1), token={"month": "mtd", "quarter": "qtd", "year": "ytd"}[unit])
    if how == "year_earlier":
        return Period(add_months(p.start, -12), add_months(p.end, -12), p.unit, p.offset - 12 // STEP[p.unit] if p.unit else 0)
    if how == "rolling":                  # that many days back from today
        return Period(d - timedelta(days=days - 1), d + timedelta(days=1), token="last_30_days" if days == 30 else None)
    if how == "short":                    # the last weeks of the period are cut off
        return Period(p.start, p.end - timedelta(days=max(3, days // 4)))
    if how == "open_ended":               # a start and no end
        return Period(p.start, None)
    if how == "missing":                  # no period at all
        return Period(None, None)
    raise ValueError(how)


SHIFTS = ("previous", "to_date", "year_earlier", "rolling", "short", "open_ended", "missing")
