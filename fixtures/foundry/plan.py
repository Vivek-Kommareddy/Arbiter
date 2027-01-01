"""A query as a plan. The invented Genie writes SQL from a plan, and a planted fault is a change to the plan."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime

from fixtures.foundry import calendar as cal
from fixtures.foundry.spec import METRICS, NEIGHBOUR, Scenario

MEASURES = {  # metric: (aggregate, column). The first five are asked about; the others are what a wrong answer uses instead.
    "net_amount": ("sum", "amount"), "row_count": ("count", "row_id"), "customers": ("count_distinct", "customer_id"), "avg_amount": ("avg", "amount"), "completion": ("rate", "complete"),
    "gross_amount": ("sum", "gross"), "unit_count": ("sum", "units"), "households": ("count_distinct", "household_id"), "avg_gross": ("avg", "gross"), "pending_share": ("rate", "pending")}
OTHER_AGGREGATE = {"sum": "avg", "avg": "sum", "count_distinct": "count", "rate": "count"}
REGIONS, TIERS = ("a", "b", "c", "d"), ("x", "y", "z")
ASKED = {"region": "b", "tier": "y"}                 # the value the question names
OTHER = {"region": "c", "tier": "z"}
CHANGES: dict = {}                                   # faults brought by families kept elsewhere: kind -> (plan, how) -> the plan with the fault in it


@dataclass(frozen=True)
class Intent:
    """What one question asks for. `metric` None is a question that does not say which of two measures it means."""
    metric: str | None = "net_amount"
    window: str = "last_month"
    segment: str | None = None
    value: str | None = None


@dataclass(frozen=True)
class Plan:
    metric: str
    aggregate: str
    column: str
    period: cal.Period
    source: str = "certified"
    status: bool = True                               # only completed rows, as the certified definition says
    segment: tuple = ()                               # ((column, operator, value), ...)
    lines: bool = False                               # joined to the line table: one row becomes several
    convert: bool | None = None                       # other currencies turned into the reporting one. None: the measure is already in one
    having: bool = False                              # small customers dropped after grouping
    local_time: bool = False                          # days cut at local midnight, not at the reporting one
    limit: int = 0                                    # only the first rows read
    null_zero: bool = False                           # missing amounts counted as nought
    agent: str = "own"
    unit: str = ""                                    # how the figure is said: "", thousands, millions, fraction
    wrap: str = ""                                    # what is done to the total at the end, as SQL around "{}"
    seen: tuple = field(default=())                   # a row filter: the regions this person may read

    @property
    def joins_tier(self) -> bool:
        return any(c == "tier" for c, _, _ in self.segment)


def certified(i: Intent, at: datetime, fiscal: int = 1, currencies: bool = False) -> Plan:
    metric = i.metric or "net_amount"                 # a question that does not say is meant as the net figure
    agg, col = MEASURES[metric]
    return Plan(metric, agg, col, cal.period(i.window, at.date(), fiscal), status=agg != "rate", convert=True if currencies and col in ("amount", "gross") else None, segment=((i.segment, "=", i.value or ASKED[i.segment]),) if i.segment else ())


def faulty(p: Plan, i: Intent, s: Scenario, at: datetime, standalone: bool = True) -> Plan:
    """The plan Genie runs for this question in this scenario. A fault reaches only the questions it applies to:
    the same measure, and for a wrong period the same kind of period. A question asked in full loses nothing."""
    if i.metric is None and s.has("ask"):             # it should have asked which one. What else went wrong goes wrong here too
        p = replace(p, **_measure("gross_amount"))
    elif i.metric is None or i.metric != s.metric:
        return p
    d = at.date()
    for f in s.faults:
        if f.kind == "source":
            p = replace(p, source=f.how)
        elif f.kind == "agent":
            p = replace(p, source="desk", agent="other")
        elif f.kind in ("measure", "knowledge", "definition"):
            p = replace(p, **_measure(NEIGHBOUR[i.metric]))
        elif f.kind == "window" and i.window == s.window:
            p = replace(p, period=cal.shifted(p.period, f.how, d))
        elif f.kind == "aggregate":
            p = replace(p, aggregate=OTHER_AGGREGATE[p.aggregate])
        elif f.kind == "filter":
            if f.how == "no_status":
                p = replace(p, status=False)
            elif f.how == "extra_region":
                p = replace(p, segment=p.segment + (("region", "=", "a"),))
            elif p.segment:
                (c, _, v), rest = p.segment[0], p.segment[1:]
                p = replace(p, segment={"no_segment": rest, "other_segment": ((c, "=", OTHER[c]),) + rest, "negated": ((c, "!=", v),) + rest}[f.how])
        elif f.kind == "join":
            p = replace(p, lines=True)
        elif f.kind == "unit":
            p = replace(p, unit=f.how)
        elif f.kind == "unmodelled":
            p = replace(p, **{"currency": {"convert": False}, "having": {"having": True}, "timezone": {"local_time": True}, "row_limit": {"limit": 40},
                              "null_as_zero": {"null_zero": True}}[f.how])
        elif f.kind == "context" and not standalone:
            p = replace(p, **{"segment": {"segment": ()}, "window": {"period": cal.period("ytd", d) if i.window != "ytd" else cal.period("last_year", d)},
                              "over": {"segment": (("region", "=", ASKED["region"]),)}}[f.how])
        elif f.kind in CHANGES:
            p = CHANGES[f.kind](p, f.how)
    return p


def _measure(metric: str) -> dict:
    agg, col = MEASURES[metric]
    return {"aggregate": agg, "column": col}


def neighbours(s: Scenario) -> list[str]:
    return [m for m in METRICS if m != s.metric][:2]
