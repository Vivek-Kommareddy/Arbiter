"""Context Keeper: What had the person asked for by this turn?

A follow-up such as "And in March?" means what the earlier turns had set. This agent puts the whole request together from the
turns of the same person, and holds the SQL behind the answer against it: did Genie One drop a filter the person had set, or
keep one they had left behind? A question that names its own metric starts afresh, so whatever an earlier question had set
is over by then.

It reports a slip only where the conversation shows it. A condition missing from a question that stands alone is a wrong
filter and no matter of context; a condition nobody in the conversation spoke of was never carried over. It asks no model.
"""
from __future__ import annotations

import re
from datetime import date

from agents.base import Agent, Ctx
from board.findings import Finding
from core import certified, periods, sqldiff, sqlshape
from core.platform import Asked


OPAQUE = ("other", "notother", "semi", "anti", "like", "notlike")      # conditions that may hold a segment nobody can see in them


class ContextKeeper(Agent):
    name, version = "context_keeper", "1"
    question = "What had the person asked for by this turn?"

    def run(self, ctx: Ctx) -> list[Finding]:
        ev = [{"table": "turns", "id": ctx.turn["turn_id"]}]
        asked, context, earlier = ctx.asked(), ctx.context(), ctx.earlier()
        if ctx.dangling():              # "And last month?" that nothing completes: what is meant is open
            return [Finding(self.name, "ambiguous_slot", {"slot": "metric"}, ev, 0.8)]
        out = [Finding(self.name, "resolved_request", self._request(ctx, asked), ev, 0.9 if asked.metric else 0.6)]
        if context.ambiguous:
            fits = sum(v.kind == "neighbor_metric" for v in context.variants)
            return out + [Finding(self.name, "ambiguous_slot", {"slot": "metric", **({"candidates": fits} if fits > 1 else {})}, ev, 0.85)]
        if not earlier or ctx.failed_turn():
            return out
        value = self._read(ctx, ctx.turn)
        if value is None:               # whether anything was dropped cannot be seen, so nothing is called clear
            return [Finding(self.name, "skipped", {"reason": "not_applicable"})] if asked.changed else out
        followed = asked.changed or asked.turns_used > 1
        period = self._window(ctx, asked, earlier, value, ev) if followed else []
        if period is None or self._dropped(ctx, asked, earlier, value, followed) is None:
            return [Finding(self.name, "skipped", {"reason": "not_applicable"})]        # gone, and nobody can see whether it was there before
        return out + self._segment(ctx, asked, earlier, value, followed, ev) + period

    @staticmethod
    def _request(ctx: Ctx, asked: Asked) -> dict:
        word = lambda v: certified.token(str(v).lower().replace(" ", "_")) if v else None  # noqa: E731
        day = lambda v: v if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(v or "")) else None  # noqa: E731
        value = {"metric": word(ctx.metric()), "window": next((word(w) for w in (asked.window, ctx.context().window) if w and periods.named(w)), None), "window_start": day(asked.window_start), "window_end": day(asked.window_end),
                 "grain": word(asked.grain), "has_segment": bool(asked.segment or ctx.context().segment), "turns_used": asked.turns_used, "changed": asked.changed}
        return {k: v for k, v in value.items() if v is not None}

    @staticmethod
    def _read(ctx: Ctx, turn: dict) -> sqlshape.Value | None:
        """The figure behind a turn, when the statement could be read whole and returns one. A count over joined tables is of the one
        the certified route counts."""
        if not ctx.cfg.get("features.sql_parser", True):
            return None
        shape = sqlshape.read(turn.get("sql"), turn.get("time"), ctx.cfg.get("calendar.timezone", "UTC"), ctx.cfg.get("calendar.fiscal_year_start_month", 1))
        if shape.quality != "exact" and set(shape.reasons) != {"unknown_period"} or len(shape.values) != 1:
            return None
        alts, route = shape.values[0], ctx.route()
        v, *more = sqldiff.counted_from(alts, route) if route and len(alts) > 1 else alts
        if any((x.period, x.filters) != (v.period, v.filters) for x in more):
            return None
        return None if v.mixed or v.loose or "filter" in v.unknown or any(f.op in OPAQUE for f in v.filters) else v

    # -- the segment ---------------------------------------------------------------------
    def _segment(self, ctx: Ctx, asked: Asked, earlier: list[dict], value, followed: bool, ev: list) -> list[Finding]:
        now = ctx.turn.get("question")
        held = [f for f in value.filters if f.op == "in" and len(f.values) == 1]
        out = [Finding(self.name, "context_lost", {"slot": "segment"}, ev, 0.85)] if self._dropped(ctx, asked, earlier, value, followed) else []
        kept = self._certified(ctx)
        for f in held:
            v = next(iter(f.values))
            left_behind = isinstance(v, str) and any(_names(t.get("question"), v) for t in earlier) and not _names(now, v) and not (asked.segment and sqldiff._same(asked.segment, v) is not False)
            if left_behind and (_segment_value(ctx, f.column, v) if kept is None else sqldiff._name(f.column) not in kept):
                out.append(Finding(self.name, "context_overcarried", {"slot": "segment"}, ev, 0.85))
                break
        return out

    def _dropped(self, ctx: Ctx, asked: Asked, earlier: list[dict], value, followed: bool) -> bool | None:
        """Is the segment the person had set gone from this statement, and was it in one before? Genie One can only lose what it had. Where the
        turns before left it out as well, the same filter is missing each time, and that is a wrong filter. None: gone, and whether it was there
        before cannot be read."""
        spoke = [t for t in earlier if _names(t.get("question"), asked.segment)] if followed and asked.segment else []
        if not spoke or _names(ctx.turn.get("question"), asked.segment) or any(sqldiff._same(asked.segment, x) is not False for f in value.filters for x in f.values):
            return False
        since = [self._read(ctx, t) for t in earlier[earlier.index(spoke[0]):]]
        before = since[-1]
        if not (column := self._column(ctx, asked.segment, before)) or column in {sqldiff._name(f.column) for f in value.filters} or not self._could_be_seen(ctx, value, before):
            return False                # another value in that column is a wrong filter
        if any(s and any(sqldiff._same(asked.segment, x) is not False for f in s.filters if f.op == "in" for x in f.values) for s in since):
            return True
        return None if None in since else False

    @staticmethod
    def _could_be_seen(ctx: Ctx, value, before) -> bool:
        """Would a statement that kept the segment show it as a filter? Not when it reads a table of its own (`orders_west`): only
        the tables of the turn before and of the certified route are known to hold every segment."""
        route, was = ctx.route(), before
        known = [t.lower() for t in [*(was.refs.values() if was else []), *((route.source, route.base) if route else [])] if t]
        one = lambda a, b: a == b or a.endswith("." + b) or b.endswith("." + a)  # noqa: E731
        return all(t and any(one(t.lower(), k) for k in known) for t in value.refs.values())

    @staticmethod
    def _column(ctx: Ctx, segment: str, was) -> str | None:
        """The column that holds the segment: as the certified route says, or as the SQL of the turn before did."""
        route = ctx.route()
        held = list(route.filters.items()) if route else []
        held += [(f.column, v) for f in was.filters if f.op == "in" and len(f.values) == 1 for v in f.values] if was else []
        return next((sqldiff._name(c) for c, v in held if not isinstance(v, (list, tuple, set)) and sqldiff._same(segment, v) is not False), None)

    @staticmethod
    def _certified(ctx: Ctx) -> set[str] | None:
        """The columns the certified route itself holds to a value, or None when it does not say: such a condition belongs to the metric."""
        route = ctx.route()
        return None if route is None or {"filters", "segment"} & set(route.unknown) else {sqldiff._name(c) for c in route.filters}

    # -- the period --------------------------------------------------------------------------
    def _window(self, ctx: Ctx, asked: Asked, earlier: list[dict], value, ev: list) -> list[Finding] | None:
        """The period of a follow-up: the one the turn before had, or none at all where the conversation had set one. Any other wrong period
        was not carried over from anywhere, and is Forensic's to report. So is a missing one that this very turn had named. None: it may have been
        lost, misread or wrong from the start. The turn speaks of a time and does not clearly ask about it, or tools fall back on this period and a year was spoken of."""
        if not all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d or "")) for d in (asked.window_start, asked.window_end)) or not value.period or "window" in value.unknown:
            return []
        want, own = (asked.window_start, asked.window_end), ctx.names_its_period()
        if value.period == (periods.ALL,):
            since = [self._read(ctx, t) for t in earlier] if own is False else []
            if any(s and s.period != value.period for s in since):
                return [Finding(self.name, "context_lost", {"slot": "window"}, ev, 0.8)]
            return None if own is None or None in since else []        # no statement before had one either: it is missing each time
        read = [periods.as_interval(got if got[-1][1] % periods.DAY != 1 else ((*got[:-1], (got[-1][0], got[-1][1] - 1)))) for got in value.period]      # up to midnight of a day: with that day, or without it
        if None in read or any(ctx.one_period((w.start.isoformat(), w.end.isoformat()), want) for w in read):
            return []
        before = self._read(ctx, earlier[-1])
        if before is not None and before.period == value.period:
            if not own:                 # the turn before was to have this period as well, and got the same wrong one; or nobody can tell
                return None
            return [Finding(self.name, "context_overcarried", {"slot": "window"}, ev, 0.85)]
        if any(w.start.isoformat() == want[0] and abs((w.end - date.fromisoformat(want[1])).days) <= 1 for w in read):
            return []                   # the period asked for, give or take its last day, which is Forensic's to report
        stock = next((s for w in read if (s := self._stock(ctx, w))), None)
        if stock and (stock != "ytd" or re.search(r"\byear\b|\bytd\b|\bannual", str(ctx.turn.get("question") or ""), re.I) or "year" in str(asked.window or "")):
            return None
        days, now = (date.fromisoformat(want[1]) - date.fromisoformat(want[0])).days, periods.clock(ctx.turn.get("time"), str(ctx.cfg.get("calendar.timezone") or "UTC")).now
        if stock == "ytd" and now and 28 <= days <= 92 and periods.floor(now.date(), "month" if days <= 31 else "quarter") == date(now.year, 1, 1):
            return None                 # in January the year so far is the month so far as well: lost, or the running month taken for the one asked for
        return [Finding(self.name, "context_lost", {"slot": "window"}, ev, 0.7)] if stock else []

    @staticmethod
    def _stock(ctx: Ctx, w) -> str | None:
        """What a tool falls back on when it has lost the period: the year so far, or the whole year before."""
        at, tz = str(ctx.turn.get("time") or ""), ctx.cfg.get("calendar.timezone", "UTC")
        return next((name for name in ("ytd", "last_year") if (y := periods.window(name, at, tz=tz)) and w.start == y.start and abs((w.end - y.end).days) <= 1), None)


def _names(text: str | None, value: str) -> bool:
    """Does the text speak of this value, in its own words?"""
    words = re.findall(r"[a-z0-9]+", str(value).lower())
    said = re.findall(r"[a-z0-9]+", str(text or "").lower())
    return bool(words) and any(said[i:i + len(words)] == words for i in range(len(said)))


def _segment_value(ctx: Ctx, column: str, value: str) -> bool:
    """Is this one of the segments an admin listed for a metric, on that column?"""
    return any(sqldiff._name(c) == sqldiff._name(column) and any(str(v).lower() == value.lower() for v in vals)
               for m in certified.metrics(ctx.cfg).values() for c, vals in m.segments.items())
