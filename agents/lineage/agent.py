"""Lineage: were the tables behind the answer sound when it was given?

It looks at the tables the figure was read from, and up to three levels at what feeds the columns that figure uses, all as
they were at the time of the answer. A table that was cited and fed nothing is not a source, however old it is.

Three things can make a table suspect: it was not loaded in time, it failed a quality check, or it changed just before the
answer. Each is only a suspicion. A nightly reload, an OPTIMIZE and a new column all change a table and leave the figure
alone. So before a table is blamed the figure itself is read on two versions of the table, over the days both versions had
whole: one that moved it is `material: yes`; one that did not is a lead for a reader (`source_changed`) and blames nobody.
Where no second version can be read the answer is `material: unknown`, and rule set 2 leaves that to a person.

When a table stopped because the one that feeds it stopped, the one furthest up is named.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import timedelta

from agents.base import Agent, Ctx, trial
from agents.repairer import figures
from board.findings import Finding
from core import sqldiff, util
from core.platform import Interval

BUDGET, MOST = 0.3, 12                 # what the second look may cost on one case, and how many tables are looked at


@dataclass
class Suspect:
    asset: str
    check: str                         # freshness | quality | changed_just_before, or what the history shows it was
    hours: float | None
    depth: int = 0
    cited: str | None = None           # the table of the answer that this one feeds
    operation: str | None = None
    material: str = "unknown"


class Lineage(Agent):
    name, version = "lineage", "2"
    question = "Were the tables behind the answer sound?"

    def run(self, ctx: Ctx) -> list[Finding]:
        turn, out = ctx.turn, []
        ev = [{"table": "turns", "id": turn["turn_id"]}]
        r = figures.read(ctx)
        reads, spare = self._reads(ctx, r)
        bench, healthy, suspects, dark, deepest, whole = figures.Bench(ctx, r, BUDGET), [], [], [], 0, bool(reads)
        for table in reads:
            feeds, known = self._upstream(ctx, table, r)
            whole = whole and known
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
                s = self._suspect(ctx, asset, h, depth, table)
                if s is None:
                    healthy.append(asset)
                else:
                    s.material = self._material(ctx, r, bench, s, table)
                    suspects.append(s)
        guilty = [s for s in suspects if s.material != "no"]
        named = self._origins(guilty)
        for s in named:
            value = {"asset": s.asset, "check": s.check, "age_hours": s.hours, "depth": s.depth, "cited": s.cited, "material": s.material, "at_turn": True}
            out.append(Finding(self.name, "source_unhealthy", {k: v for k, v in value.items() if v is not None}, ev, {"freshness": 0.9, "changed_just_before": 0.8}.get(s.check, 0.85) if s.material != "unknown" or s.depth == 0 else 0.7))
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
            out[0].cost = bench.cost
        return out or [Finding(self.name, "skipped", {"reason": "not_applicable"})]       # no table whose state is known

    # -- which tables ------------------------------------------------------------------------------
    @staticmethod
    def _reads(ctx: Ctx, r) -> tuple[list[str], list[str]]:
        """(the tables the figure was read from, cited tables that had no part in it). When the statement cannot be read, every cited table counts."""
        cited = [a for a in ctx.turn.get("cited_assets") or [] if a and not a.startswith("agent:")]
        used = [figures.full_name(ctx, t) for t in r.tables]
        if not used:
            return cited, []
        return used, [a for a in cited if not any(sqldiff._table(a, t) for t in used)]

    @staticmethod
    def _upstream(ctx: Ctx, table: str, r) -> tuple[list[tuple[str, int]], bool]:
        """(what feeds the figure through this table with its distance, whether lineage was known). An edge that names the columns it fills, none of them used here, feeds something else."""
        edges = ctx.platform.lineage(table, int(ctx.cfg.get("lineage.max_depth", 3)))
        if edges is None:
            return [], False
        used, level, seen, out = figures.columns(r, table), [table], {table.lower()}, []
        for depth in range(1, int(ctx.cfg.get("lineage.max_depth", 3)) + 1):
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
    @staticmethod
    def _suspect(ctx: Ctx, asset: str, h, depth: int, table: str) -> Suspect | None:
        near = ctx.cfg.threshold("changed_just_before_hours", 24)
        changed = h.changed_hours_before if h.changed_hours_before is not None and 0 <= h.changed_hours_before <= near else None
        if h.fresh is not False and h.quality_ok is not False and changed is None:
            return None
        s = Suspect(asset, "freshness" if h.fresh is False else "quality" if h.quality_ok is False else "changed_just_before", h.age_hours if changed is None or h.fresh is False else changed, depth, table)
        if s.check == "freshness":
            return s
        events = ctx.platform.history(asset, ctx.turn["time"]) or []
        at = util.parse_ts(ctx.turn["time"])
        ago = lambda e: (at - util.parse_ts(e.at)).total_seconds() / 3600  # noqa: E731
        if s.check == "changed_just_before":
            last = min(events, key=lambda e: abs(ago(e) - changed), default=None)
            if last is not None and abs(ago(last) - changed) <= 1.0:
                s.operation = last.operation
                if last.operation == "schema_change":
                    s.check = "schema_change"
        else:
            loads = [e for e in events if e.operation == "data_load" and e.rows is not None and ago(e) >= 0]
            if len(loads) >= 4:        # the last load brought far fewer rows than the ones before it
                s.operation, usual = "data_load", statistics.median(e.rows for e in loads[:-1])
                if usual and loads[-1].rows < 0.5 * usual:
                    s.check = "partial_load"
        return s

    # -- did it move the figure ------------------------------------------------------------------------
    def _material(self, ctx: Ctx, r, bench, s: Suspect, table: str) -> str:
        """yes, no or unknown. The figure is the answer's own where it can be read again, the certified one otherwise."""
        if s.operation == "metadata":
            return "no"                # nothing that OPTIMIZE or a comment does can reach a row
        held, ours = figures.windows(r.value), r.certified.get("window")
        window = (ours if ours in held else held[0]) if held else None if r.value else ours       # where the dates have two readings, either will do here
        certified = bool(sqldiff._table(table, r.certified.get("source")))
        now = ctx.turn["time"]
        if s.check == "freshness":
            return self._missing(bench, r, window, certified, util.parse_ts(now), s.hours)
        before, written = self._before(ctx, s)
        if not certified or before is None:
            return "unknown"
        a, b = (self._figure(bench, r, self._closed(window, written), at) for at in (before, now))
        tol = ctx.cfg.threshold("judge_tolerance", 0.02)
        return "unknown" if b is None or a is None else "no" if figures.same(a, b, tol) else "yes"

    @staticmethod
    def _before(ctx: Ctx, s: Suspect) -> tuple[str | None, object]:
        """(a moment just before the change, when the version that was current then was written). None when no earlier version is on record."""
        at = util.parse_ts(ctx.turn["time"])
        found = ctx.platform.history(s.asset, ctx.turn["time"]) or []
        events = [util.parse_ts(e.at) for e in found]
        hit = [t for t in events if s.operation is None or s.operation == "data_load" or abs((at - t).total_seconds() / 3600 - (s.hours or 0)) <= 1.0]
        if not hit or len(events) < 2:
            return None, None
        written = [t for e, t in zip(found, events) if t < max(hit) and e.operation != "metadata"]
        return util.iso(max(hit) - timedelta(minutes=1)), max(written, default=max(hit))

    @staticmethod
    def _closed(window: Interval | None, version) -> Interval | None:
        """The part of the period that was over when this version was written: it cannot hold the days after that, and that is no fault."""
        if window is None:
            return None
        end = min(window.end, version.date())
        return Interval(window.start, end) if window.start < end else None

    @staticmethod
    def _figure(bench, r, window: Interval | None, at: str | None) -> float | None:
        if window is None:
            return None
        mine = bench.mix([c for c in ("measure", "aggregate", "filter", "join") if r.used.get(c) is not None], window=window)
        return bench.value(mine, at)

    def _missing(self, bench, r, window: Interval | None, certified: bool, at, hours: float | None) -> str:
        """A table that stopped loading holds nothing after its last load. The figure asks for those days, or it does not."""
        if window is None or hours is None:
            return "unknown"
        stopped = (at - timedelta(hours=hours)).date()
        end = min(window.end, at.date())             # today is never whole
        if end > stopped + timedelta(days=1):
            if not certified:
                return "yes"
            tail = self._figure(bench, r, Interval(max(window.start, stopped + timedelta(days=1)), end), util.iso(at))
            return "unknown" if tail else "yes"      # rows for days after the last load: they came some other way, and the age is not the whole story
        if not certified or window.end > stopped:
            return "unknown"
        # Every day asked for was over before the last load. Only a late correction could still be missing: look at whether the last loads still moved it.
        early, late = (self._figure(bench, r, window, util.iso(t)) for t in (max(at - timedelta(hours=hours + 48), util.parse_ts(window.end.isoformat() + "T12:00:00+00:00")), at))
        return "unknown" if early is None or late is None else "no" if figures.same(early, late, bench.ctx.cfg.threshold("judge_tolerance", 0.02)) else "unknown"

    @staticmethod
    def _origins(guilty: list[Suspect]) -> list[Suspect]:
        """One table for each way down to the answer: a table that is stale because the one above it stopped is not the origin."""
        out = []
        for s in guilty:
            above = [o for o in guilty if o.cited == s.cited and o.depth > s.depth and (o.check == s.check or o.material == "yes")]
            if not above and s.asset not in [o.asset for o in out]:
                out.append(s)
        return out
