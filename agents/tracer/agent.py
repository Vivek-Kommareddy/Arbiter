"""Tracer — how much did it matter?

Reads signals built from traces and audit logs: follow-ups, shares, schedules,
artifacts and notifications. Also reads how the same question was rated by
different teams: teams differ only when the ratings divide along team lines more
than chance would (core/stats.py), each person counted once.
"""
from __future__ import annotations

from agents.base import Agent, Ctx
from board.findings import Finding
from core import privacy, stats

STRENGTH = {"split": "clear", "none": "none", "inconclusive": "unclear"}


class Tracer(Agent):
    name, version = "tracer", "2"
    question = "How much did it matter?"

    def run(self, ctx: Ctx) -> list[Finding]:
        store, case = ctx.store, ctx.case
        members = store.select("signals", {"turn_id": ("in", case["turn_ids"] or [case["turn_id"]])})
        same = store.select("turns_redacted", {"pattern_key": case["pattern_key"]}, columns=["turn_id", "team", "person_hash", "time"]) if case["pattern_key"] else []
        value = {"tier": max([s["impact_tier"] or 0 for s in members] or [0]),
                 "follow_ups": sum(s["follow_ups"] or 0 for s in members),
                 "shared": any(s["share"] for s in members), "scheduled": any(s["schedule"] for s in members),
                 "artifact": any(s["artifact"] for s in members), "notified": any(s["notification"] for s in members),
                 "similar_turns": len(same)}
        out = [Finding(self.name, "impact", value, [{"table": "signals", "id": case["turn_id"]}], 0.9)]

        split = self._split(ctx, same)
        return out + ([Finding(self.name, "rating_split", split, [{"table": "signals", "id": case["turn_id"]}], 0.85 if split["follows_team_lines"] else 0.5)] if split else [])

    @staticmethod
    def _split(ctx: Ctx, same: list[dict]) -> dict | None:
        """How the teams that rated this question divide, or None when nobody disagrees with anybody. A person who rated the
        same question more than once has one say, the last: ten clicks by one person are no team."""
        turns = {t["turn_id"]: t for t in same}
        rated = [s for s in ctx.store.select("signals", {"turn_id": ("in", list(turns))}) if s["thumb"] in ("up", "down")] if turns else []
        last: dict = {}
        for s in sorted(rated, key=lambda s: (s["thumb_time"] or turns[s["turn_id"]]["time"] or "", s["turn_id"])):
            t = turns[s["turn_id"]]
            if t["team"] not in (None, "", "unknown"):
                last[t["person_hash"] or t["turn_id"]] = (t["team"], 1 if s["thumb"] == "up" else -1)
        ratings = list(last.values())
        if {r for _, r in ratings} != {1, -1} or len({t for t, _ in ratings}) < 2:
            return None
        test = stats.split_test(ratings)
        clear = test["verdict"] == "split" and len(ratings) >= ctx.cfg.threshold("split_rating_min", 4)
        likes = {t: sum(r for team, r in ratings if team == t) for t in {t for t, _ in ratings}}
        floor = int(ctx.cfg.get("privacy.min_group_size", 5))
        shown = lambda teams: sorted({privacy.safe_team(ctx.store, t, floor) for t in teams})  # noqa: E731
        return {"teams_up": shown(t for t, n in likes.items() if n > 0), "teams_down": shown(t for t, n in likes.items() if n < 0), "ratings": len(ratings),
                "follows_team_lines": bool(clear), "strength": "clear" if clear else "unclear" if test["verdict"] == "split" else STRENGTH[test["verdict"]], "p_value": test["p_value"]}
