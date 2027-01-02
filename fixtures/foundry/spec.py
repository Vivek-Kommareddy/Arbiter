"""One scenario, as a frozen record of choices. It holds no figure, no name and no text, and it imports nothing from
the product: what is true of a scenario is fixed here, before anything is built or run.

`signature` is what makes two scenarios different inputs. The company (its names) and the scale (its amounts) are not
in it, so a renamed company or a larger one never counts as a new test.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields, replace


@dataclass(frozen=True, order=True)
class Fault:
    """One planted fault: what kind, and how it shows."""
    kind: str
    how: str = ""


# Faults in how the question was answered. Each is a change to the query plan, or to what happens around it.
AI = {"source": ("legacy", "sandbox", "snapshot", "raw"), "agent": ("desk",), "measure": ("neighbour",), "knowledge": ("neighbour",), "ask": ("neighbour",),
      "window": ("previous", "to_date", "year_earlier", "rolling", "short", "open_ended", "missing"), "aggregate": ("other",),
      "filter": ("no_status", "no_segment", "other_segment", "extra_region", "negated"), "join": ("lines",), "unit": ("thousands", "millions", "fraction"),
      "context": ("segment", "window", "over"), "access_gap": ("denied", "not_authorized"), "tool_error": ("timeout", "tool")}
UNKNOWN = {"unmodelled": ("currency", "having", "timezone", "row_limit", "null_as_zero")}        # real faults with no name in the taxonomy
DATA = {"stale": ("quarter", "half", "most"), "partial": ("quarter", "half", "most"), "duplicates": ("quarter", "half", "most"), "nulls": ("quarter", "half", "most"),
        "units_changed": ("quarter", "half", "most"), "upstream_stale": ("depth_1", "depth_2", "depth_3")}
ORG = {"definition": ("other",)}                                                                 # two certified definitions, and the answer used the other one
FAULTS = {**AI, **UNKNOWN, **DATA, **ORG}
FAILED = ("access_gap", "tool_error")                                                            # the turn gave no answer at all
READS = ("source", "agent")                                                                      # the answer came from another table

METRICS = {"net_amount": "sum", "row_count": "count", "customers": "count_distinct", "avg_amount": "avg", "completion": "rate"}
NEIGHBOUR = {"net_amount": "gross_amount", "row_count": "unit_count", "customers": "households", "avg_amount": "avg_gross", "completion": "pending_share"}
SEGMENTS = (None, "region", "tier")                                                              # tier sits on a second table, joined many to one
LAYERS = {  # every other choice, and its plain value first
    "clock": ("mid_month", "month_start", "month_end", "quarter_start", "year_start", "leap_day", "after_leap", "late_year"),
    "fiscal": (1, 2, 4, 7, 10),
    "question": ("what_was", "show_me", "give_me", "bare", "how_did", "period_first"),
    "wording": ("plain", "total_is", "bold", "table", "sourced", "note_after", "change_after", "as_of", "count_first", "year_first", "before_after", "breakdown",
                "bullet", "range_note"),
    "number": ("commas", "decimals", "short", "words", "symbol", "code", "european", "digits"),
    "sql": ("alias", "bare_table", "no_alias", "cte", "subquery", "two_ctes", "renamed", "case_when", "filter_clause", "cast", "commented", "lower", "backticks",
            "round_coalesce", "group_by_all"),
    "dates": ("range", "token", "between", "trunc", "date_literal", "make_date", "parts", "to_date"),
    "cited": ("read", "with_dimension", "bare_name", "with_unrelated", "none"),
    "remark": ("none", "direction", "value", "polite", "negated", "breakdown", "question"),
    "checker": ("right", "none", "noise", "factor_1000", "factor_100", "factor_2", "factor_1_1", "factor_half", "other_period", "other_definition", "no_segment"),
    "told": ("bare", "period", "full"),                      # how much the checker says about what it measured
    "page": ("found", "absent", "missed", "unknown"),        # the definition page: there, not there, there but not found by the search, cannot tell
    "definitions": (1, 2),
    "context": ("full", "sparse"),                           # what the ontology gives back: the whole certified route, or a name and an owner
    "access": ("open", "row_filter", "policy_only", "unknown"),
    "conversation": ("single", "follow_up", "switch"),
    "raters": ("alone", "agree", "split", "small_split"),
    "repeat": ("steady", "flaky_10", "flaky_50"),
    "change": ("none", "optimize", "reload", "add_column", "restore"),      # a harmless operation the same morning
    "decoy": ("none", "stale_unrelated", "stale_after_period", "stale_side_column"),
    "delay": (0, 6, 72, 720),                                # hours until the case is worked; the table has been repaired by then
    "outage": ("none", "verify", "describe", "asset_health", "ask", "resolve", "store"),
    "outage_at": (0, 1, 2, 3, 5),
}
NOT_COUNTED = ("company", "scale")
CORRECTED = ("corrected_up", "corrected_down")               # the owner of the table put its amounts right that morning: a change that moves the figure, and no fault
MORE: dict[str, tuple] = {"change": CORRECTED}               # choices that the layers do not draw: this one for `figure_corrected` alone, and those that families kept elsewhere bring with them (families.py)


@dataclass(frozen=True)
class Scenario:
    metric: str = "net_amount"
    window: str = "last_month"
    segment: str | None = None
    faults: tuple = ()
    clock: str = "mid_month"
    fiscal: int = 1
    question: str = "what_was"
    wording: str = "plain"
    number: str = "commas"
    sql: str = "alias"
    dates: str = "range"
    cited: str = "read"
    remark: str = "none"
    checker: str = "right"
    told: str = "bare"
    page: str = "found"
    definitions: int = 1
    context: str = "full"
    access: str = "open"
    conversation: str = "single"
    raters: str = "alone"
    repeat: str = "steady"
    change: str = "none"
    decoy: str = "none"
    delay: int = 0
    outage: str = "none"
    outage_at: int = 0
    company: int = 0
    scale: int = 0

    def has(self, *kinds: str) -> bool:
        return any(f.kind in kinds for f in self.faults)

    def how(self, kind: str) -> str | None:
        return next((f.how for f in self.faults if f.kind == kind), None)

    def without(self, kind: str) -> "Scenario":
        return replace(self, faults=tuple(f for f in self.faults if f.kind != kind))

    def signature(self) -> tuple:
        """What was put in, without names and amounts."""
        return tuple(getattr(self, f.name) for f in fields(self) if f.name not in NOT_COUNTED)

    def structure(self) -> tuple:
        """A coarser count: the same without the calendar and without how the text and the SQL are written."""
        surface = ("clock", "fiscal", "question", "wording", "number", "sql", "dates", "remark")
        return tuple(getattr(self, f.name) for f in fields(self) if f.name not in NOT_COUNTED + surface)

    def to_json(self) -> str:
        """Only what differs from the plain scenario."""
        plain = Scenario()
        return json.dumps({k: v for k, v in asdict(self).items() if v != getattr(plain, k) and not (k == "faults" and not v)}, sort_keys=True)

    @staticmethod
    def from_json(text) -> "Scenario":
        d = dict(json.loads(text) if isinstance(text, str) else text)
        if "faults" in d:
            d["faults"] = tuple(sorted(Fault(**f) if isinstance(f, dict) else Fault(*f) for f in d["faults"]))
        return Scenario(**d)


def plant(*faults) -> tuple:
    """`plant("window:previous", "stale:half")` as a sorted tuple of faults."""
    return tuple(sorted(Fault(*f.split(":")) for f in faults))


def problem(s: Scenario) -> str | None:
    """Why this record cannot exist, or None. A contradiction is refused here, so it is never counted or graded."""
    kinds = [f.kind for f in s.faults]
    for f in s.faults:
        if f.how not in FAULTS.get(f.kind, ()):
            return f"no such fault {f.kind}:{f.how}"
    for name, values in LAYERS.items():
        if getattr(s, name) not in values + MORE.get(name, ()):
            return f"no such {name}"
    if s.metric not in METRICS or s.segment not in SEGMENTS:
        return "no such metric or segment"
    if len(set(kinds)) != len(kinds):
        return "one fault of each kind"
    if s.has(*FAILED) and len(kinds) > 1:
        return "a turn that failed shows no second fault"
    if sum(k in DATA for k in kinds) > 1 or sum(k in READS for k in kinds) > 1 or sum(k in ("measure", "knowledge", "ask", "definition") for k in kinds) > 1:
        return "two faults in the same place"
    if s.has("unmodelled") and s.has("aggregate", "join", "unit"):
        return "two faults in the same place"
    if s.has("aggregate") and s.metric in ("row_count",):
        return "no other total for a count of rows"
    if s.has("aggregate") and s.has("measure", "knowledge", "ask", "definition") and s.metric in ("completion", "customers"):
        return "the second fault hides the first"
    if s.has("join") and s.metric in ("customers", "avg_amount", "completion"):
        return "repeated rows do not move this measure"
    if s.how("unit") == "fraction" and (s.metric != "completion" or s.has("ask")) or s.how("unit") in ("thousands", "millions") and s.metric in ("completion", "avg_amount", "row_count", "customers"):
        return "no such unit for this measure"
    if s.how("filter") in ("no_segment", "other_segment", "negated") and not s.segment or s.how("filter") == "extra_region" and s.segment == "region":
        return "no such filter"
    if s.how("filter") == "no_status" and s.metric == "completion":
        return "the rate has no status filter"
    if s.has("knowledge") and s.page != "absent":
        return "missing knowledge means there is no page"
    if s.has("measure", "definition") and s.page == "absent":
        return "with no page, a wrong measure is missing knowledge"
    if s.has("definition") and s.definitions < 2:
        return "another definition needs a second definition"
    if s.has("definition") and s.metric not in ("net_amount", "avg_amount"):
        return "one definition only for this measure"
    if s.definitions == 2 and s.metric not in ("net_amount", "avg_amount"):
        return "one definition only for this measure"
    if s.has("context"):
        need = {"segment": s.conversation == "follow_up" and s.segment, "window": s.conversation == "follow_up" and s.segment and not s.has("window"), "over": s.conversation == "switch" and not s.segment}
        if not need[s.how("context")] or s.has("filter", "ask"):
            return "nothing to lose from the conversation"
    if s.conversation == "follow_up" and (s.has("ask") or not s.segment):
        return "a follow-up needs something said before"
    if s.has("window") and s.how("window") in ("rolling",) and s.window == "last_30_days" or s.how("window") == "to_date" and s.window in ("ytd", "last_30_days", "fiscal_ytd"):
        return "the same period"
    if s.window in ("last_fiscal_quarter", "fiscal_ytd") and s.fiscal == 1:
        return "the fiscal year is the calendar year"
    if s.window not in ("last_fiscal_quarter", "fiscal_ytd") and s.fiscal != 1:
        return "the fiscal year plays no part"
    if s.how("unmodelled") == "currency" and s.metric not in ("net_amount",) or s.how("unmodelled") == "null_as_zero" and s.metric != "avg_amount" or \
            s.how("unmodelled") == "having" and s.metric != "net_amount":
        return "no such fault for this measure"
    if s.access == "row_filter" and (s.segment == "region" or s.faults):
        return "the row filter is its own cause"
    if s.checker == "no_segment" and not s.segment or s.checker == "other_definition" and s.metric not in ("net_amount", "avg_amount"):
        return "nothing for the checker to get wrong"
    if s.decoy == "stale_after_period" and s.has(*DATA):
        return "the table is already unsound"
    if s.has("units_changed") and s.metric not in ("net_amount", "avg_amount") or s.has("nulls") and s.metric not in ("net_amount",):
        return "this data fault does not reach the measure"
    if (s.outage == "none") != (s.outage_at == 0):
        return "an outage has a place"
    if s.has(*FAILED) and (s.wording, s.number, s.sql, s.dates) != ("plain", "commas", "alias", "range"):
        return "a failed turn shows no answer"
    return None
