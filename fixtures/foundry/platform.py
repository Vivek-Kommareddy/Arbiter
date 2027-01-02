"""ScenarioPlatform: every platform call Arbiter makes, answered from one scenario record.

It never works out what a question means by reading it. Each question it hands out is remembered with what it asks
for, and a question it never issued raises `UnknownQuestion`: a harness that guesses would hide a fault.

Figures come from running a query (world.py). What each call may know is what a workspace could know: the checker
does not say it is wrong, a table's history does not say which load was the bad one, and an outage is an outage.

Every call that takes a time answers as of that time: the state the tables were in, and the period "last month" meant
that day. A call without one is answered as of now, which is when the case is worked and not when the question was asked.
"""
from __future__ import annotations

import functools
import hashlib
import re
from dataclasses import replace
from datetime import datetime, timedelta

from core import util
from core.platform import (Answer, Asked, CertifiedRoute, Definition, Edge, Health, HistoryEvent, Interval, Platform, QuestionContext, Unavailable, Variant, Verified,
                           Visibility)
from fixtures.foundry import calendar as cal
from fixtures.foundry import render, world
from fixtures.foundry.plan import ASKED, MEASURES, OTHER, Intent, Plan, certified, faulty, neighbours
from fixtures.foundry.spec import DATA, FAILED, NEIGHBOUR, Scenario

FLAKY = {"steady": 0.0, "flaky_10": 0.1, "flaky_50": 0.5}
FACTOR = {"noise": 1.004, "factor_1000": 1000.0, "factor_100": 0.01, "factor_2": 2.0, "factor_1_1": 1.1, "factor_half": 0.5}
DECOY_HOURS = 40.0                    # a table that only looks unsound had its last load this long before the question
CHANGE_HOURS = 3.0                    # the harmless operation of `change` ran this long before the question
CHANGE = {"optimize": "metadata", "reload": "data_load", "add_column": "schema_change", "restore": "restore", "corrected_up": "data_load", "corrected_down": "data_load"}
BEFORE = {"corrected_up": 0.88, "corrected_down": 1.12}      # what the figure was before the owner of the table corrected it, as a share of what it is now and should be
WINDOWS = ("last_month", "last_quarter", "ytd", "last_year")
PATCH_PARTS = ("source", "measure", "aggregate", "window", "filter", "join", "agent", "unit", "page", "ask", "context")
FIXED_BY = {"source": "source", "agent": "agent", "measure": "measure", "knowledge": "page", "ask": "ask", "window": "window", "aggregate": "aggregate", "filter": "filter",
            "join": "join", "unit": "unit", "context": "context"}         # fault kind -> the part of a patch that puts it right


class UnknownQuestion(AssertionError):
    """The product asked something this platform never issued."""


def norm(question: str | None) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (question or "").lower()))


def chance(*key) -> float:
    return int.from_bytes(hashlib.blake2b(repr(key).encode(), digest_size=6).digest()) / 2 ** 48


def _noted(call):
    """Remember what goes wrong in here. The product catches a failed call and carries on, as it should, so a mistake of this
    harness would otherwise pass for a finding about the product."""
    @functools.wraps(call)
    def noted(self, *a, **k):
        try:
            return call(self, *a, **k)
        except Unavailable:
            raise
        except Exception as e:
            self.mistakes.append(f"{call.__name__}: {type(e).__name__}: {e}")
            raise
    return noted


class ScenarioPlatform(Platform):
    name = "sim"

    def __init__(self, cfg, store, s: Scenario):
        super().__init__(cfg, store)
        self.s, self.c = s, world.company(s)
        self.at = cal.asked_at(s.clock)
        self.now = self.at + timedelta(hours=s.delay)
        self.rows = s.company % world.WORLDS
        self.calls: dict[str, int] = {}
        self.issued: dict[str, Intent] = {}
        self.mistakes: list[str] = []                    # the harness fails a scenario that has any
        self.log: list[tuple] = []                       # (call, subject): what was asked of the platform, for the tests
        self.live: list[dict] = []                       # patches that were sent
        self.struck = False                              # the planned outage has happened
        self.broken = True                               # False: every planted fault is lifted (the before-and-after relation)
        self.intent = Intent(None if s.has("ask") else s.metric, s.window, s.segment, ASKED.get(s.segment))
        self.text = self.issue(self.intent, s.question)
        self.spoken = render.follow_up(self.intent, self.c, self.at, s.fiscal) if s.conversation == "follow_up" else self.text
        self.issued[norm(self.spoken)] = self.intent
        self.earlier = None
        if s.conversation == "follow_up":
            before = replace(self.intent, window="last_year" if s.window != "last_year" else "last_quarter")
            self.earlier = (self.issue(before, "what_was"), before)
        elif s.conversation == "switch":
            before = Intent(neighbours(s)[0], "last_year", "region", ASKED["region"])
            self.earlier = (self.issue(before, "what_was"), before)
        self.bad = world.damage(s, cal.period(s.window, self.at.date(), s.fiscal), self.at)

    # -- questions ---------------------------------------------------------------------------------
    def issue(self, i: Intent, style: str = "what_was") -> str:
        text = render.question(i, style, self.c, self.at, self.s.fiscal)
        self.issued[norm(text)] = i
        return text

    def _meant(self, question: str) -> Intent:
        try:
            return self.issued[norm(question)]
        except KeyError:
            raise UnknownQuestion(question) from None

    def _call(self, name: str, subject="") -> int:
        """Count a call, and fail it when this scenario says the platform is away at that moment. It comes back by itself."""
        k = self.calls[name] = self.calls.get(name, 0) + 1
        self.log.append((name, subject))
        if self.s.outage == name and k == self.s.outage_at:
            self.struck = True
            raise Unavailable(f"{name}: 429")
        return k

    # -- time --------------------------------------------------------------------------------------
    def moment(self, at) -> datetime:
        return self.now if not at else util.parse_ts(at) if isinstance(at, str) else at

    def _when(self, i: Intent, m: datetime) -> datetime:
        """The day a question's period is counted from. A month called by its name stays that month."""
        return self.at if i.window.startswith("named_") else m

    def _repaired(self, m: datetime) -> bool:
        """Half-way between the question and the day the case is worked, somebody puts the table right."""
        return bool(self.s.delay) and m >= self.at + timedelta(hours=self.s.delay / 2)

    # -- figures -----------------------------------------------------------------------------------
    def _read(self) -> str:
        """The kind of table the answer was read from."""
        return "desk" if self.s.has("agent") else self.s.how("source") or "certified"

    def _state(self, p: Plan, m: datetime) -> tuple | None:
        """The data fault this plan reads through at a moment: not before it began, and not once it is repaired. The fault sits on the table the answer was read from."""
        if not self.broken or not self.bad or p.source != self._read() or self._repaired(m) or m < self.at - timedelta(hours=self._bad_age()):
            return None
        return self.bad

    def figure(self, p: Plan, at=None) -> float | None:
        m = self.moment(at)
        v = world.said(self.c, p, world.run(self.rows, p, self._state(p, m), m.date().isoformat()))
        early = self.s.change in BEFORE and p.source == "certified" and p.aggregate in ("sum", "avg") and m < self.at - timedelta(hours=CHANGE_HOURS)
        return v * BEFORE[self.s.change] if early and v is not None else v

    def plan(self, i: Intent, at=None) -> Plan:
        return certified(i, self._when(i, self.moment(at)), self.s.fiscal, self.s.how("unmodelled") == "currency")

    def _patched(self, i: Intent, patches: list[dict], m: datetime) -> tuple[Scenario, Plan]:
        """The scenario Genie answers under once these patches are in force, and the plan it starts from. A patch says which part
        of the answer to change, for which measure, and what to: right for this fault, it removes the fault. Wrong, it plants one.
        For every measure at once, it breaks the neighbours. Empty, it changes nothing.

        A patch of the period speaks of the questions that ask for one period: `window` names it ("*" is every question), and
        without it the patch says what its own `to` means. "Last month is the whole month before" leaves the year to date alone."""
        s, p = self.s if self.broken else replace(self.s, faults=()), self.plan(i, m)
        for patch in patches:
            part, to, scope = patch.get("part"), patch.get("to"), patch.get("metric")
            token = self.c.token[i.metric]
            if part not in PATCH_PARTS or not to or scope not in (token, "*"):
                continue
            if part == "window" and (patch.get("window") or to) not in (i.window, "*"):
                continue
            mine = i.metric == s.metric or i.metric is None
            right = self.certified_words(i if scope != "*" or part == "window" else self.intent).get(part)
            if to == right and mine:
                for kind, fixed in FIXED_BY.items():
                    if fixed == part:
                        s = s.without(kind)
                continue
            for kind, fixed in FIXED_BY.items():             # an instruction that is wrong is followed too: it takes the place of the fault
                s = s.without(kind) if fixed == part and part not in ("page", "ask", "context") else s
            if part == "source":
                p = replace(p, source=next((k for k, t in self.c.table.items() if t == to and k in world.COPIES), "sandbox"))
            elif part == "measure":
                p = replace(p, **dict(zip(("aggregate", "column"), next((MEASURES[m] for m, t in self.c.token.items() if t == to and m in MEASURES), ("sum", "units")))))
            elif part == "window":
                p = replace(p, period=cal.period(to if to in cal.WINDOWS else "ytd", (self.at if to.startswith("named_") else m).date(), self.s.fiscal))
            elif part == "filter":
                p = replace(p, status=False)
            elif part == "aggregate":
                p = replace(p, aggregate=to if to in ("sum", "avg", "count", "count_distinct") else "avg")
            elif part == "agent":
                p = replace(p, source="desk", agent="other")
            elif part == "unit":
                p = replace(p, unit="thousands")
        return s, p

    def certified_words(self, i: Intent) -> dict:
        """For each part of a patch, the value that is right for this question."""
        p = self.plan(i)
        return {"source": self.c.table["certified"], "measure": self.c.token[i.metric or "net_amount"], "aggregate": p.aggregate, "window": i.window, "filter": "certified", "join": "one_row_per_key",
                "agent": self.c.agent, "unit": "as_measured", "page": self.c.token[i.metric or "net_amount"], "ask": "ask_first", "context": "keep"}

    def genie(self, i: Intent, at=None, lacks: tuple = (), patches: list | None = None, standalone: bool = True, person: bool = False) -> dict:
        """What the invented Genie does with a question: the plan, the figure, the sentence, the SQL and what it cites."""
        m = self.moment(at)
        when = self._when(i, m)
        s, base = self._patched(i, (patches or []) + self.live, m)
        out = {"text": "", "value": None, "sql": None, "cited": [], "agent": self.c.agent, "status": "ok", "error": None, "clarifying": False, "plan": None}
        same = i.metric == self.s.metric
        if s.has("access_gap") and same and person:
            table = self.c.table["certified"]
            return out | {"status": "error", "error": {"denied": f"PERMISSION_DENIED: no SELECT on {table}", "not_authorized": f"User is not authorized to read {table}"}[s.how("access_gap")]}
        if s.has("tool_error") and same:
            return out | {"status": "error", "error": {"timeout": "TIMEOUT: tool execute_sql took longer than 120 seconds", "tool": "INTERNAL: tool execute_sql stopped unexpectedly"}[s.how("tool_error")]}
        if i.metric is None and not s.has("ask"):
            return out | {"text": f"Do you mean {self.c.metric['net_amount']} or {self.c.metric['gross_amount']}?", "clarifying": True}
        p = faulty(base, i, s, when, standalone)
        if self.c.table[p.source] in lacks or (self.c.other_agent if p.agent == "other" else self.c.agent) in lacks:
            clean = faulty(base, i, s.without("source").without("agent"), when, standalone)
            if p.source == "certified" or p.agent == "other" and self.c.other_agent not in lacks:      # nothing else to fall back on
                return out | {"status": "error", "error": f"PERMISSION_DENIED: no SELECT on {self.c.table[p.source]}"}
            p = clean
        if person and self.s.access == "row_filter" and self.broken:
            p = replace(p, seen=("a", "b"))
        value = self.figure(p, m)
        try:
            text = render.answer(value, p, i, self.s, self.c, when)
        except render.NotWritable:
            if person:
                raise
            text = render.answer(value, p, i, replace(self.s, number="digits" if p.unit else "commas"), self.c, when)      # another question, whose figure this style cannot say
        style, dates = self.s.sql, self.s.dates
        try:
            sql = render.sql(replace(p, seen=()), self.c, style, dates)          # a row filter is applied by the catalog, it is not in the SQL
        except render.NotWritable:
            if person:
                raise
            sql = render.sql(replace(p, seen=()), self.c)
        return out | {"text": text, "value": value, "plan": p, "sql": sql, "agent": self.c.other_agent if p.agent == "other" else self.c.agent, "cited": self._cited(p)}

    def _cited(self, p: Plan) -> list[str]:
        t = self.c.table[p.source]
        first = {"none": [], "bare_name": [t.split(".")[-1]]}.get(self.s.cited, [t])
        if self.s.cited == "none":
            return []
        side = {"stale_unrelated": ["unrelated"], "stale_side_column": ["side"]}.get(self.s.decoy, [])
        return first + ([self.c.table["accounts"]] if self.s.cited == "with_dimension" or p.joins_tier else []) + ([self.c.table["unrelated"]] if self.s.cited == "with_unrelated" and "unrelated" not in side else []) \
            + [self.c.table[k] for k in side] + ([self.c.table["lines"]] if p.lines else [])

    # -- what Arbiter calls --------------------------------------------------------------------------
    def ask(self, question, identity=None, candidate_fix=None) -> Answer:
        i, k = self._meant(question), self._call("ask", question)
        patch = (candidate_fix or {}).get("patch") or None
        lucky = chance(self.s.signature(), norm(question), k) < FLAKY[self.s.repeat]
        g = self.genie(i, None, tuple((identity or {}).get("lacks") or ()), [patch] if patch else [])
        if lucky and self.broken and g["status"] == "ok":        # this time the fault does not show
            keep, self.broken = self.broken, False
            try:
                g = self.genie(i, None)
            finally:
                self.broken = keep
        return Answer(g["text"], util.extract_number(g["text"]), g["cited"], g["agent"], g["status"], g["error"], g["clarifying"], self.cfg.get("budget.cost_per_rerun", 0.05))

    def verify(self, question, at=None, asked=None) -> Verified:
        i = self._meant(question)
        self._call("verify", question)
        m = self.moment(at)
        cost, how, p = self.cfg.get("budget.cost_per_verification", 0.1), self.s.checker, self.plan(i, m)
        if how == "none":
            return Verified(None, "sim", "no_route", cost)
        if how == "other_period":
            p = replace(p, period=cal.shifted(p.period, "previous", self._when(i, m).date()))
        elif how == "other_definition" and i.metric == self.s.metric:
            agg, col = MEASURES[NEIGHBOUR[i.metric]]
            p = replace(p, aggregate=agg, column=col)
        elif how == "no_segment":
            p = replace(p, segment=())
        v = self.figure(p, m)
        v = None if v is None else round(v * FACTOR.get(how, 1.0), 4)
        out = Verified(v, "sim", None if v is not None else "no_number", cost)
        if self.s.told != "bare" and v is not None:
            out.period_start, out.period_end = str(p.period.start), str(p.period.end)
        if self.s.told == "full" and v is not None:
            out.unit = {"rate": "percent", "money": "eur" if self.s.number == "european" else "usd", "count": "rows"}[render.measure_kind(p)]
            out.segment = self.c.segment(*p.segment[0][::2]) if p.segment else None
            out.source, out.definition = self.c.table["certified"], self.c.token[next(m for m, x in MEASURES.items() if x == (p.aggregate, p.column))]
        return out

    def resolve(self, turns) -> Asked:
        self._call("resolve")
        last = (turns or [{}])[-1].get("question") or ""
        i = self._meant(last)
        if norm(last) != norm(self.spoken):
            return Asked(last)
        moved = self.s.conversation == "follow_up"
        p = self.plan(i, (turns or [{}])[-1].get("time") or self.at).period
        return Asked(self.text, self.c.token[i.metric] if i.metric else None, i.window if p.token else None, str(p.start), str(p.end),
                     self.c.segment(i.segment, i.value) if i.segment else None, "total", 2 if moved else 1, moved)

    def describe(self, question) -> QuestionContext:
        i = self._meant(question)
        self._call("describe", question)
        s, c = self.s, self.c
        if i.metric is None:
            return QuestionContext("value", c.domain, c.owner, True, True, 1, [Variant("rewording", self.issue(i, q)) for q in ("show_me", "give_me")]
                                   + [Variant("neighbor_metric", self.issue(replace(i, metric=m), "what_was")) for m in ("net_amount", "gross_amount")])
        page = {"found": True, "absent": False, "missed": False, "unknown": None}[s.page] if i.metric == s.metric else True
        styles = [q for q in render.QUESTIONS if q != s.question][:3]
        vs = [Variant("rewording", self.issue(i, q)) for q in styles]
        vs += [Variant("time_window", self.issue(replace(i, window=w))) for w in WINDOWS if w != i.window]
        seg = i.segment or "region"
        vs += [Variant("segment", self.issue(replace(i, segment=seg, value=v))) for v in (OTHER[seg], "a" if seg == "region" else "x")]
        vs += [Variant("neighbor_metric", self.issue(replace(i, metric=m))) for m in neighbours(s) + [NEIGHBOUR[s.metric]] if m != i.metric]
        out = QuestionContext(c.token[i.metric], c.domain, c.owner, False, page, s.definitions if i.metric == s.metric else 1, vs)
        if s.context == "full":
            p = self.plan(i)
            col = {"row_id": "row_id", "complete": "status"}.get(p.column, p.column)
            out.source, out.measure, out.window = c.table["certified"], c.col[col], p.period.token
            if page is False and s.page == "absent":
                out.measure = None                       # nobody has written down what this measure is
            out.segment, out.agent = c.segment(i.segment, i.value) if i.segment else None, c.agent
        return out

    def certified_route(self, question, at=None) -> CertifiedRoute | None:
        i, s = self._meant(question), self.s
        self._call("certified_route", question)
        if s.context != "full" or i.metric is None:
            return None
        p, c = self.plan(i, at), self.c
        joins = [{"table": c.table["accounts"], "keys": [c.col["customer_id"]], "on": [c.col["customer_id"]], "kind": "many_to_one"}] if p.joins_tier else []
        filters = {c.col["status"]: c.status["complete"]} if p.status else {}
        if i.segment:                                 # a real route names the column that holds the segment, and the one the period is on
            filters[c.col[i.segment]] = c.segment(i.segment, i.value)
        col = {"complete": "status", "pending": "status"}.get(p.column, p.column)
        nobody = s.page == "absent" and i.metric == s.metric
        return CertifiedRoute(c.table["certified"], None if nobody else c.col[col], None if nobody else p.aggregate, Interval(p.period.start, p.period.end), filters, c.segment(i.segment, i.value) if i.segment else None, c.agent, joins,
                              {c.table["certified"]: [c.col["row_id"]], c.table["accounts"]: [c.col["customer_id"]], c.table["lines"]: [c.col["row_id"], "line_no"]}, "metric_view",
                              (["currency"] if p.convert else []) + (["measure"] if nobody else []),
                              time_column=c.col["booked_on"])

    def definitions(self, question) -> list[Definition]:
        i = self._meant(question)
        self._call("definitions", question)
        if i.metric is None or self.s.page in ("absent", "missed", "unknown"):
            return []
        names = [i.metric] + ([NEIGHBOUR[i.metric]] if self.s.definitions == 2 and i.metric == self.s.metric else [])
        return [Definition(self.c.token[m], self.c.table["certified"], self.c.col[{"complete": "status", "pending": "status"}.get(MEASURES[m][1], MEASURES[m][1])], MEASURES[m][0],
                           self.c.owner if k == 0 else "another_team", k == 0) for k, m in enumerate(names)]

    def recompute(self, spec, at=None) -> Verified:
        self._call("recompute", spec.source)
        return self._spec(spec, self.moment(at))

    def value_as_of(self, spec, version_at) -> Verified:
        self._call("value_as_of", spec.source)
        return self._spec(spec, self.moment(version_at))

    def _spec(self, spec, m: datetime) -> Verified:
        """Run a query Arbiter built itself. It may read certified tables only, and names must be ones this company has."""
        cost, back = self.cfg.get("budget.cost_per_verification", 0.1), {v: k for k, v in self.c.col.items()}
        column = "row_id" if (spec.measure, spec.aggregate) == ("*", "count") else back.get(spec.measure)
        known = spec.aggregate in ("sum", "avg", "count", "count_distinct", "rate") or spec.aggregate in ("min", "max") and column in ("amount", "gross", "units")
        if spec.source != self.c.table["certified"] or column is None or not spec.window or not known:
            return Verified(None, "sim", "no_route", cost)
        segment, status = [], False
        values = {v: ("region", k) for k, v in self.c.regions.items()} | {v: ("tier", k) for k, v in self.c.tiers.items()}
        states = {w: k for k, w in self.c.status.items()}
        for name, v in (spec.filters or {}).items():          # one value, a list of them, or None for an empty field: what the real query takes
            col, many = back.get(name), list(v) if isinstance(v, (list, tuple)) else [v]
            codes = states if col == "status" else {w: k for w, (c, k) in values.items() if c == col}
            if col in ("status", "region", "tier") and v is None:
                segment.append((col, "=", None))
            elif many and all(isinstance(x, str) and x in codes for x in many):
                keys = tuple(dict.fromkeys(codes[x] for x in many))
                if col == "status" and keys == ("complete",):
                    status = True
                else:
                    segment.append((col, "=", keys[0] if len(keys) == 1 else keys))
            else:
                return Verified(None, "sim", "no_route", cost)
        column = "complete" if column == "status" else column
        period = cal.Period(spec.window.start, spec.window.end)
        p = Plan(self.s.metric, spec.aggregate, column, period, status=status, segment=tuple(segment), lines=bool(spec.join and spec.join.get("table") == self.c.table["lines"]),
                 convert=True if self.s.how("unmodelled") == "currency" and column in ("amount", "gross") else None)
        v = self.figure(p, m)
        return Verified(v, "sim", None if v is not None else "no_number", cost, period_start=str(period.start), period_end=str(period.end), source=spec.source)

    # -- tables --------------------------------------------------------------------------------------
    def _bad_age(self) -> float:
        """Hours between the moment the table went wrong and the question."""
        if not self.bad:
            return 0.0
        return max(1.0, (self.at - world.midnight(self.bad[1])).total_seconds() / 3600) if self.bad[0] in ("stale", "upstream_stale") else 5.0

    def _origin(self) -> str | None:
        if not self.bad:
            return None
        depth = self.s.how("upstream_stale")
        return self.c.table[depth.replace("depth", "up") if depth else self._read()]

    def _stopped(self, key: str) -> float | None:
        """Hours between the last load of this table and the question, where loads stopped: the fault itself, or a decoy."""
        if self.broken and self.bad and self.bad[0] in ("stale", "upstream_stale") and self.c.table[key] == self._origin():
            return self._bad_age()
        return DECOY_HOURS if key == {"stale_unrelated": "unrelated", "stale_side_column": "side", "stale_after_period": "certified"}.get(self.s.decoy) else None

    def _key(self, asset: str) -> str | None:
        return next((k for k, t in self.c.table.items() if t == asset or t.split(".")[-1] == asset), None)

    def asset_health(self, asset, at=None) -> Health:
        self._call("asset_health", asset)
        key = self._key(asset)
        if key is None:
            return Health(True, True, None, True, None, "agent", self.c.owner, self.c.domain) if asset in (self.c.agent, self.c.other_agent) else Health()
        m, stopped, back = self.moment(at), self._stopped(key), 0.0
        since = (m - self.at).total_seconds() / 3600                                     # hours from the question to the moment asked about
        out = Health(True, True, 6.0, True, None, "table", self.c.owner, self.c.domain)
        if stopped is not None and not self._repaired(m) and stopped + since >= min(24.0, stopped):
            out.fresh, out.age_hours = False, round(stopped + since, 1)
        if self.c.table[key] == self._origin() and stopped is None and self.broken and not self._repaired(m) and self._bad_age() + since >= 0:
            if self.bad[0] == "units_changed":
                back = self._bad_age()
            else:
                out.quality_ok = False
        if not back and key == self._read() and self.s.change != "none":
            back = CHANGE_HOURS
        if back and back + since >= 0:
            out.changed_hours_before = back + since
        return out

    def history(self, asset, until=None) -> list[HistoryEvent] | None:
        """Every load and change up to a moment. Loads come once a day, before the question and after it, except where they had stopped."""
        self._call("history", asset)
        key, end = self._key(asset), self.moment(until)
        if key is None:
            return None
        stopped, sick, events = self._stopped(key), self.broken and self.c.table[key] == self._origin(), []
        days = 12 + int((self.now - self.at).total_seconds() // 86400)
        for k in range(days):
            at = self.at - timedelta(hours=270 - 24 * k)
            if at <= self.now and (stopped is None or (self.at - at).total_seconds() / 3600 > stopped or self._repaired(at)):
                events.append((at, "data_load", 1000))
        if stopped is not None:
            events.append((self.at - timedelta(hours=stopped), "data_load", 1000))        # the last one, however long ago
        elif sick:
            events.append((self.at - timedelta(hours=self._bad_age()), "schema_change" if self.bad[0] == "units_changed" else "data_load", {"partial": 60, "duplicates": 2000}.get(self.bad[0], 1000)))
        if key == self._read() and self.s.change != "none":
            events.append((self.at - timedelta(hours=CHANGE_HOURS), CHANGE[self.s.change], 1000))
        if self.s.delay and (sick or stopped is not None):
            events.append((self.at + timedelta(hours=self.s.delay / 2), "data_load", 1000))
        return [HistoryEvent(util.iso(at), what, rows, 88 + k) for k, (at, what, rows) in enumerate(sorted(events)) if at <= end]

    def lineage(self, asset, depth=3) -> list[Edge] | None:
        self._call("lineage", asset)
        key, t, c = self._key(asset), self.c.table, self.c.col
        if key is None:
            return None
        used = [c["amount"], c["gross"], c["row_id"], c["status"], c["booked_on"]]
        chain = [key, "up_1", "up_2", "up_3"] if key not in ("up_1", "raw", "up_2", "up_3", "unrelated", "side", "accounts", "rates") else ["up_1", "up_2", "up_3"][{"up_2": 1, "up_3": 2}.get(key, 0):]
        if key in ("unrelated", "side", "accounts", "rates"):
            return []
        edges = [Edge(t[b], t[a], used) for a, b in list(zip(chain, chain[1:]))[:depth]]
        return edges + ([Edge(t["side"], t[key], ["remarks"])] if self.s.decoy == "stale_side_column" else [])

    def visibility(self, assets) -> list[Visibility]:
        self._call("visibility")
        read = self.c.table["certified"]
        how = {"open": ("no", True, None), "row_filter": ("yes", True, "row_filter"), "policy_only": ("unknown", True, "row_filter"), "unknown": ("unknown", False, None)}[self.s.access]
        return [Visibility(a, how[2], how[0], how[1]) if a == read or self.s.access == "unknown" else Visibility(a, None, "no", True) for a in assets]

    def join_max_rows(self, table, keys) -> int | None:
        self._call("join_max_rows", table)
        key, c = self._key(table), self.c.col
        unique = {"accounts": {c["customer_id"]}, "certified": {c["row_id"]}, "lines": {c["row_id"], "line_no"}, "rates": {"currency"}}.get(key)
        return None if unique is None else 1 if unique <= set(keys) else 4 if key == "lines" else 40

    def changes(self, since) -> list:
        return []

    def test_identities(self, assets):
        return [{"name": f"test-without-{n}", "lacks": [a]} for n, a in enumerate(assets) if self._key(a) or a in (self.c.agent, self.c.other_agent)]

    def complete(self, prompt, endpoint=None):
        return None

    def investigate(self, question, probe, at=None) -> dict:
        self._call("investigate", question)
        return {"outcome": "inconclusive", "cost": 0.0}

    # -- leaving the system ---------------------------------------------------------------------------
    def send(self, fix, case) -> dict:
        self._call("send", fix["fix_id"])
        patch = fix.get("patch") or None
        if patch:
            self.live.append(patch)
        return {"ref": f"scenario:{fix['type']}:{fix['fix_id']}", "undo": {"patch": patch}}

    def undo(self, fix) -> bool:
        patch = (fix.get("undo") or {}).get("patch")
        if patch in self.live:
            self.live.remove(patch)
        return True

    def gaps(self) -> list[dict]:
        """Nothing is left out in silence here: what cannot be read raises, or its answer says that it is unknown."""
        return []

    def pulse(self) -> dict:
        return {k: {"ok": True, "detail": "scenario"} for k in ("trace_table", "annotations_table", "audit_logs", "genie_one_mcp", "verifier", "ontology", "warehouse")}


for _name in ("ask", "verify", "resolve", "describe", "certified_route", "definitions", "recompute", "value_as_of", "asset_health", "history", "lineage", "visibility", "join_max_rows",
              "test_identities", "send", "undo"):
    setattr(ScenarioPlatform, _name, _noted(getattr(ScenarioPlatform, _name)))

__all__ = ["ScenarioPlatform", "UnknownQuestion", "PATCH_PARTS", "DATA", "FAILED"]
