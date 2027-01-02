"""Lineage: were the tables behind the answer sound when it was given?

It looks at the tables the figure was read from, and up to three levels at what feeds the columns that figure uses, all as
they were at the time of the answer. A table that was cited and fed nothing is not a source, however old it is.

A table can be called late minutes after the answer although it was called on time at the answer, with no load in between. Then
it had not been loaded in time for the answer either, and nobody had noticed yet. So a second look is taken shortly after the
answer. What only that look shows is posted with `at_turn: false`, and a person decides unless the figure shows more.

Three things can make a table suspect: it was not loaded in time, it failed a quality check, or it changed just before the
answer. Each is only a suspicion. A nightly reload, an OPTIMIZE and a new column all change a table and leave the figure
alone. So before a table is blamed the figure itself is asked for again, on the certified source only:

- after a change or a failed check, now and on the version from before all the changes of the last day, over the days both
  versions had whole. Not around the latest change alone: the bad load may have been followed by a good one or an OPTIMIZE.
  An older version still tells which of two versions is the odd one: a table that was put right is not blamed for it.
- after loads that stopped, for the days since then and for the same weekdays before: none now and some then. A business that was
  closed looks the same. So either a table that feeds this one went on, or it has been still for longer than a holiday takes, or
  the calendar of closed days an admin keeps (`freshness.closed_days`) says that some of these were working days.
  Where the answer counts only some of the rows, the whole table must hold none for those days: a small group may have a quiet day.

`material: yes` means that rows are missing for days that had some, `no` that the figure is the same over every day asked for. All else
is `unknown`, posted below the review threshold: a person looks. So is a figure that moved at one change and stayed there. A bad load
does that, and so does a correction that the owner made on purpose: the record holds both figures and not which one is right.
The finding then carries both (`figure_before`, `figure_after`).

When a table stopped because the one that feeds it stopped, the one furthest up is named.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta

from agents.base import Agent, Ctx, trial
from agents.repairer import figures
from board.findings import Finding
from core import sqldiff, util
from core.platform import Interval

BUDGET, MOST = 0.3, 12                 # what the second look may cost on one case, and how many tables are looked at
IN_PARTS = 0.9                         # the same, where one figure takes several queries (a rate, a condition turned round) or two periods are looked at
HOLIDAY = 14                           # days without a load that a business which was simply closed may explain
SOON = 2.0                             # hours after the answer: a table that is late by then, and was not loaded since, was due at the answer
UNTESTED = 0.6                         # a suspicion nobody could test: below the review threshold
WEIGHT = {"yes": 2, "unknown": 1, "no": 0}


@dataclass
class Suspect:
    asset: str
    check: str                         # freshness | quality | changed_just_before, or what the history shows it was
    hours: float | None
    depth: int = 0
    cited: str | None = None           # the table of the answer that this one feeds
    operation: str | None = None
    since: datetime | None = None      # the first change of its rows that may have done it
    material: str = "unknown"
    moved: tuple | None = None         # the figure before the change and after it, where the change moved it
    at_turn: bool = True               # found as the table stood at the answer, and not by a look taken soon after it

    @property
    def weight(self) -> int:
        """How much speaks against it: a shown gap and a figure that moved go before a suspicion nobody could test."""
        return 2 if self.moved else WEIGHT[self.material]


class Lineage(Agent):
    name, version = "lineage", "2"
    question = "Were the tables behind the answer sound?"

    def run(self, ctx: Ctx) -> list[Finding]:
        turn, out = ctx.turn, []
        ev = [{"table": "turns", "id": turn["turn_id"]}]
        look = _Look(ctx)
        reads, spare = look.reads()
        healthy, suspects, dark, deepest, whole = [], [], [], 0, bool(reads)
        for table in reads:
            feeds, known = look.upstream(table)
            whole = whole and known and len(feeds) < MOST          # a feed nobody looked at may be the one that stopped
            for asset, depth in [(table, 0), *feeds][:MOST]:
                h = ctx.platform.asset_health(asset, turn["time"])
                if h.asset_type == "agent":
                    continue
                if not h.known:
                    whole = False
                    if depth == 0:
                        dark.append(asset)
                    continue
                deepest = max(deepest, depth)
                s = look.suspect(asset, h, depth, table) or look.soon_late(asset, depth, table)
                if s is None:
                    healthy.append(asset)
                else:
                    suspects.append(s)
        guilty = [s for s in suspects if s.material != "no"]
        named = self._origins(guilty)
        for s in named:
            value = {"asset": s.asset, "check": s.check, "age_hours": s.hours, "depth": s.depth, "cited": s.cited, "material": s.material, "at_turn": s.at_turn,
                     **(dict(zip(("figure_before", "figure_after"), s.moved)) if s.moved else {})}
            sure = 0.9 if s.material == "yes" else UNTESTED
            out.append(Finding(self.name, "source_unhealthy", {k: v for k, v in value.items() if v is not None}, ev, sure))
        for s in suspects:
            if s.material == "no" and s.operation:      # it happened, and the figure is the same without it
                out.append(Finding(self.name, "source_changed", {"asset": s.asset, "operation": s.operation, "hours_before": s.hours}, ev, 0.8))
        if not guilty and healthy + [s for s in suspects if s.depth == 0]:
            out.append(Finding(self.name, "source_healthy", {"assets": list(dict.fromkeys(healthy + [s.asset for s in suspects])), "depth": deepest, "complete": whole}, ev, 0.85))
        elif not guilty:
            out += [Finding(self.name, "source_unknown", {"asset": a, "reason": "no_history"}, ev, 0.9) for a in dark if figures.is_name(a)]
        out += [trial("source_health", {"yes": "supports", "no": "refutes"}.get(s.material, "inconclusive"), "data_wrong", s.asset, ev, value=s.hours) for s in suspects if s.material == "no" or s in named]
        out += [trial("source_health", "refutes", "data_wrong", a, ev, value=h.age_hours) for a in spare[:4] if (h := ctx.platform.asset_health(a, turn["time"])).known and (h.fresh is False or h.quality_ok is False)]
        if healthy and not suspects:
            out.append(trial("source_health", "refutes", "data_wrong", healthy[0], ev))
        out += figures.gaps(ctx)
        if out:
            out[0].cost = look.bench.cost
        return out or [Finding(self.name, "skipped", {"reason": "not_applicable"})]       # no table whose state is known

    @staticmethod
    def _origins(guilty: list[Suspect]) -> list[Suspect]:
        """One table for each way down to the answer: a table that is stale because the one above it stopped is not the origin.
        One above that stopped later did not stop it, and one whose part nobody could test does not clear one that was shown."""
        out = []
        for s in guilty:
            above = [o for o in guilty if o.cited == s.cited and o.depth > s.depth and o.weight >= s.weight
                     and (o.weight == 2 or o.check == s.check) and not (o.check == s.check == "freshness" and None not in (o.hours, s.hours) and o.hours < s.hours)]
            if not above and s.asset not in [o.asset for o in out]:
                out.append(s)
        return out


class _Look:
    """One case. The agent itself is shared between threads and keeps nothing."""

    def __init__(self, ctx: Ctx):
        self.ctx, self.r = ctx, figures.read(ctx)
        parts = isinstance(self.r.used.get("measure"), figures.Share) or any(isinstance(x, figures.Not) for x in (self.r.used.get("filter") or {}).values())
        self.bench = figures.Bench(ctx, self.r, IN_PARTS if parts or "window" in self.r.differ() else BUDGET)
        self.at, self.tol = util.parse_ts(ctx.turn["time"]), ctx.cfg.threshold("judge_tolerance", 0.02)
        self.near = ctx.cfg.threshold("changed_just_before_hours", 24)
        r, held = self.r, figures.windows(self.r.value)
        ours = r.certified.get("window")
        # The period the figure was asked for, as the comparison with the route settled it: a label may stand for other days than this
        # workspace's calendar says. Where the dates have two readings and nobody settled them, either will do here.
        self.window = r.used.get("window") or (ours if ours in held else held[0] if held else None if r.value else ours)
        self.asked = ours if r.quality == "exact" and "window" in r.differ() else None      # the statement took another period than this
        self._events: dict[str, list] = {}
        self._shut = {str(d)[:10] for d in ctx.cfg.get("freshness.closed_days") or []}
        self._rate = isinstance(r.used.get("measure"), figures.Share) and "measure" not in r.changed() and r.certified.get("measure") is not None

    # -- which tables ------------------------------------------------------------------------------
    def reads(self) -> tuple[list[str], list[str]]:
        """(the tables the figure was read from, cited tables that had no part in it). When the statement cannot be read, every cited table counts."""
        cited = [a for a in self.ctx.turn.get("cited_assets") or [] if a and not a.startswith("agent:")]
        used = [figures.full_name(self.ctx, t) for t in self.r.tables]
        if not used:
            return cited, []
        return used, [a for a in cited if not any(sqldiff._table(a, t) for t in used)]

    def upstream(self, table: str) -> tuple[list[tuple[str, int]], bool]:
        """(what feeds the figure through this table with its distance, whether lineage was known). An edge that names the columns it fills, none of them used here, feeds something else."""
        most = int(self.ctx.cfg.get("lineage.max_depth", 3))
        edges = self.ctx.platform.lineage(table, most)
        if edges is None:
            return [], False
        used, level, seen, out = figures.columns(self.r, table), [table], {table.lower()}, []
        for depth in range(1, most + 1):
            above = []
            for e in edges:
                if not any(sqldiff._table(e.downstream, t) for t in level) or e.upstream.lower() in seen:
                    continue
                if depth == 1 and e.columns is not None and used and not used & {str(c).lower() for c in e.columns}:
                    continue
                seen.add(e.upstream.lower())
                above.append(e.upstream)
                out.append((e.upstream, depth))
            level = above
        return out, True

    # -- what may be wrong with one ------------------------------------------------------------------
    def suspect(self, asset: str, h, depth: int, table: str) -> Suspect | None:
        """What speaks against this table, and whether it moved the figure. Of several things, the one that did."""
        found = []
        if h.fresh is False:
            s = Suspect(asset, "freshness", h.age_hours, depth, table)
            s.material = "no" if self.asked and self._missing(table, s.hours, self.asked) == "no" else self._missing(table, s.hours, self.window)      # the days that are missing are days nobody asked for
            if s.material == "yes" or not depth or not self._on_time(asset, s.hours):
                found.append(s)
        if h.quality_ok is False:
            found.append(self._failed(Suspect(asset, "quality", h.age_hours, depth, table)))
        elif h.changed_hours_before is not None and 0 <= h.changed_hours_before <= self.near:
            found.append(self._changed(Suspect(asset, "changed_just_before", h.changed_hours_before, depth, table)))
        return max(found, key=lambda s: s.weight, default=None)

    def soon_late(self, asset: str, depth: int, table: str) -> Suspect | None:
        """A table that was on time at the answer and is late shortly after it, without a load in between. Days later it says nothing:
        any table that stopped since would be late by then. A period that was over long before the answer misses nothing."""
        if self.window is not None and self.window.end < self.at.date() - timedelta(days=1):
            return None
        then = min(util.now(), self.at + timedelta(hours=SOON))
        gone = (then - self.at).total_seconds() / 3600
        h = self.ctx.platform.asset_health(asset, util.iso(then)) if gone > 0 else None
        if h is None or h.fresh is not False or h.age_hours is None or h.age_hours < gone:
            return None
        s = Suspect(asset, "freshness", round(h.age_hours - gone, 2), depth, table, at_turn=False)
        s.material = self._missing(table, s.hours, self.window)
        return s

    def events(self, asset: str) -> list:
        """(when, operation, rows) of everything that happened to a table up to the answer, oldest first. Empty: not known."""
        if asset not in self._events:
            found = [(util.parse_ts(e.at), e.operation, e.rows) for e in self.ctx.platform.history(asset, self.ctx.turn["time"]) or []]
            self._events[asset] = sorted((e for e in found if e[0] <= self.at), key=lambda e: e[0])
        return self._events[asset]

    def _ago(self, t: datetime) -> float:
        return (self.at - t).total_seconds() / 3600

    def _on_time(self, asset: str, hours: float | None) -> bool:
        """A table that is loaded once a week is not late after four days. Its own loads say how often it comes, where there are three of them."""
        loads = [t for t, op, _ in self.events(asset) if op == "data_load"]
        usual = statistics.median((b - a).total_seconds() / 3600 for a, b in zip(loads, loads[1:])) if len(loads) >= 3 else None
        return usual is not None and hours is not None and hours <= usual * self.ctx.cfg.threshold("freshness_grace", 1.5)

    def _failed(self, s: Suspect) -> Suspect:
        """A check that failed names no moment: any load of the last day may have done it, and an older one as well."""
        rows = [e for e in self.events(s.asset) if e[1] != "metadata"]
        near = [e for e in rows if self._ago(e[0]) <= self.near] or rows[-1:]
        if near:
            s.since, s.operation = near[0][0], near[-1][1]
        loads = [e for e in rows if e[1] == "data_load" and e[2] is not None]
        if len(loads) >= 4 and any(n >= 3 and e in near and e[2] < 0.5 * statistics.median(x[2] for x in loads[:n]) for n, e in enumerate(loads)):
            s.check = "partial_load"       # one of them brought far fewer rows than the ones before it
        s.material = self._moved(s, failed=True)
        return s

    def _changed(self, s: Suspect) -> Suspect:
        events = [e for e in self.events(s.asset) if self._ago(e[0]) <= self.near]
        flagged = min(events, key=lambda e: abs(self._ago(e[0]) - s.hours), default=None)
        rows = [e for e in events if e[1] != "metadata"]
        if flagged is not None and abs(self._ago(flagged[0]) - s.hours) <= 1:
            s.operation = flagged[1]
        s.since = rows[0][0] if rows else None
        if s.operation == "metadata":      # nothing that OPTIMIZE or a comment does can reach a row. What came with it may have
            if rows and self._moved(s) == "unknown" and s.moved:
                s.material, s.operation, s.hours = "unknown", rows[-1][1], round(self._ago(rows[-1][0]), 2)
            else:
                s.material = "no"
        else:
            s.material = self._moved(s)
        if s.operation == "schema_change":
            s.check = "schema_change"
        return s

    # -- did it move the figure ------------------------------------------------------------------------
    def _certified(self, table: str) -> bool:
        """Can the figure on this table be asked for again? Where no route is on record, that is the platform's to say: it reads certified tables and no other."""
        return bool(sqldiff._table(table, self.r.certified.get("source") if self.r.route else self.r.used.get("source")))

    def _moved(self, s: Suspect, failed: bool = False) -> str:
        """The figure now, and on the version of the answer's table from before any of the changes that may have done it."""
        written = [t for t, op, _ in self.events(s.cited) if op != "metadata"]
        if s.since is None or not self._certified(s.cited) or self.window is None or not written:
            return "unknown"
        if s.depth and not failed and written[-1] <= s.since:
            return "no"                    # the answer's table has not been written since: nothing of it has arrived there
        older = [n for n, t in enumerate(written) if t < s.since]
        older = older or ([0] if len(written) > 1 else [])      # all that is on record is from the last day: the oldest of it will have to do
        if not older:
            return "unknown"
        end = min(self.window.end, self.at.date())             # today is never whole
        first = older[-1]
        if self._closed(written[first]) is None:               # a period of a day or two: only the latest versions had it whole
            first = len(written) - 2
        if self._rate and not figures.same(self._figure(self.window, util.iso(self.at)), self.ctx.answer_value(), self.tol):
            self._rate = False                     # the platform has no such query, or the answer counts some other value, and a load can change how often that occurs alone
        now, then = self._pair(written, first)
        if now is None or then is None:
            return "unknown"
        same = figures.same(now, then, self.tol)
        if same and not failed:
            return "no"
        full = [n for n in older if n < first and written[n].date() >= end]
        far = full[0] if full else first - 1       # the oldest version that had the whole period, or else the one before
        held, early = self._pair(written, far) if far >= 0 else (None, None)
        if same:                                   # the check failed, and may have been failing for longer than a day
            if held is not None and not figures.same(held, early, self.tol):
                s.moved = (early, held)
            return "no" if held is not None and not s.moved and full else "unknown"
        between = self._figure(self._closed(written[far]), self._just(written, first)) if held is not None else None
        if between is not None and figures.same(held, early, self.tol) and not figures.same(held, between, self.tol):
            return "no" if full or not failed else "unknown"       # as it was before: the version in between was the odd one, and it has been put right
        if failed or s.operation == "restore" or between is None or figures.same(held, between, self.tol) or abs(held - between) > 2 * abs(between - early):
            s.moved = (then, now)                  # it moved here and stayed. A figure that moves as much every day was not moved by this
        return "unknown"

    def _pair(self, written: list, n: int) -> tuple[float | None, float | None]:
        """(the figure now, the figure on version n), over the days that version had whole."""
        window = self._closed(written[n]) if n >= 0 else None
        then = self._figure(window, self._just(written, n)) if window else None
        return (self._figure(window, util.iso(self.at)), then) if then is not None else (None, None)

    @staticmethod
    def _just(written: list, n: int) -> str:
        """A moment at which version n was the current one. Times are kept to the second, so not the moment it was written."""
        return util.iso(max(written[n] + timedelta(seconds=1), written[n + 1] - timedelta(minutes=1)) if n + 1 < len(written) else written[n] + timedelta(seconds=1))

    def _closed(self, version: datetime) -> Interval | None:
        """The part of the period that was over when this version was written: it cannot hold the days after that, and that is no fault."""
        end = min(self.window.end, version.date())
        return Interval(self.window.start, end) if self.window.start < end else None

    def _mine(self, window: Interval) -> dict:
        """The answer's own figure where it can be asked for again, the certified one otherwise. A rate is asked for as the certified
        rate of the same column where the platform has that in one query and it comes to the answer."""
        if not self.r.route:
            return {**self.r.used, "window": window}
        return self.bench.mix([c for c in ("measure", "aggregate", "filter", "join") if self.r.used.get(c) is not None and not (c == "measure" and self._rate)], window=window)

    def _figure(self, window: Interval | None, at: str) -> float | None:
        return self.bench.value(self._mine(window), at) if window else None

    def _open(self, days: Interval) -> list[Interval]:
        """The stretches of these days on which the business was open, as the calendar has it."""
        out, one = [], timedelta(days=1)
        for n in range((days.end - days.start).days):
            day = days.start + n * one
            if str(day) in self._shut:
                continue
            out = [*out[:-1], Interval(out[-1].start, day + one)] if out and out[-1].end == day else [*out, Interval(day, day + one)]
        return out

    def _told(self, days: Interval) -> bool:
        """Does the calendar cover these days? One that names no day of a year says nothing about that year."""
        return {str(y) for y in range(days.start.year, (days.end - timedelta(days=1)).year + 1)} <= {d[:4] for d in self._shut}

    def _went_on(self, table: str, hours: float, day) -> bool:
        """Was a table that feeds this one loaded after the loads stopped, and once `day` was over, the first one that is missing? Then there
        was something to load. One more load on the evening before a holiday shows nothing about the holiday."""
        ages = [self.ctx.platform.asset_health(a, self.ctx.turn["time"]).age_hours for a, _ in self.upstream(table)[0][:MOST]]
        return any(a is not None and a < hours - 1 and (self.at - timedelta(hours=a)).date() > day for a in ages)

    def _quiet_part(self, days: Interval, now: str) -> bool:
        """Does the table hold rows of these days for others than the answer counts? Then the loads did not stop for all of it, and a small
        group of customers may simply have had a quiet day. Not known counts as the same."""
        mine = self._mine(days)
        return bool(mine.get("filter") or mine.get("join")) and self.bench.empty({**mine, "filter": {}, "join": {}, "measure": self.bench._key() or "*", "aggregate": "count"}, now) is not True

    def _missing(self, table: str, hours: float | None, window: Interval | None) -> str:
        """A table that stopped loading holds nothing after its last load. The figure asks for those days, or it does not."""
        now = util.iso(self.at)
        if window is None or hours is None or not self._certified(table):
            return "unknown"
        last = self.at - timedelta(hours=hours)
        after, end = last.date() + timedelta(days=1), min(window.end, self.at.date())
        if end > after:
            days = Interval(max(window.start, after), end)
            back = timedelta(days=7 * -(-(end - after).days // 7))          # the same weekdays, from before the last load: a shop that is shut on Sundays misses nothing
            if self.bench.empty(self._mine(days), now) is not True:
                return "unknown"           # rows for days after the last load: they came some other way, and the age is not the whole story
            kept = self._told(days)
            open_ = self._open(days) if kept else [days]
            if not open_:
                return "no"                # closed on every one of them: there was nothing to load
            shown = any(self.bench.empty(self._mine(Interval(d.start - back, d.end - back)), now) is False for d in open_)
            if shown and self._quiet_part(days, now):
                return "unknown"
            return "yes" if shown and (kept or (self.at.date() - after).days > HOLIDAY or self._went_on(table, hours, days.start)) else "unknown"
        early = max(last - timedelta(hours=48), datetime.combine(window.end, last.timetz()).replace(hour=12, minute=0, second=0))
        if window.end > last.date() or early >= last:
            return "unknown"
        # Every day asked for was over before the last load. Only a late correction could still be missing: look at whether the last loads still moved it.
        then, held = self._figure(window, util.iso(early)), self._figure(window, now)
        return "no" if None not in (then, held) and figures.same(then, held, self.tol) else "unknown"
