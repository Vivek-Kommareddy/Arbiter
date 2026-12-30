"""Tracer — how much did it matter?

Reads signals built from traces and audit logs: follow-ups, shares, schedules,
artifacts and notifications. Also reads how the same question was rated by
different teams.
"""
from __future__ import annotations

from core import privacy
from agents.base import Agent, Ctx
from board.findings import Finding


class Tracer(Agent):
    name, version = "tracer", "1"
    question = "How much did it matter?"

    def run(self, ctx: Ctx) -> list[Finding]:
        store, case = ctx.store, ctx.case
        members = store.select("signals", {"turn_id": ("in", case["turn_ids"] or [case["turn_id"]])})
        same = store.select("turns_redacted", {"pattern_key": case["pattern_key"]}, columns=["turn_id", "team"]) if case["pattern_key"] else []
        value = {"tier": max([s["impact_tier"] or 0 for s in members] or [0]),
                 "follow_ups": sum(s["follow_ups"] or 0 for s in members),
                 "shared": any(s["share"] for s in members), "scheduled": any(s["schedule"] for s in members),
                 "artifact": any(s["artifact"] for s in members), "notified": any(s["notification"] for s in members),
                 "similar_turns": len(same)}
        out = [Finding(self.name, "impact", value, [{"table": "signals", "id": case["turn_id"]}], 0.9)]

        team_of = {t["turn_id"]: t["team"] for t in same}
        rated = [s for s in store.select("signals", {"turn_id": ("in", list(team_of))}) if s["thumb"]] if team_of else []
        up = {team_of[s["turn_id"]] for s in rated if s["thumb"] == "up"} - {"unknown", None}
        down = {team_of[s["turn_id"]] for s in rated if s["thumb"] == "down"} - {"unknown", None}
        floor = int(ctx.cfg.get("privacy.min_group_size", 5))
        up = {privacy.safe_team(store, t, floor) for t in up}
        down = {privacy.safe_team(store, t, floor) for t in down}
        if up and down:
            lines = not (up & down) and len(rated) >= ctx.cfg.threshold("split_rating_min", 4)
            out.append(Finding(self.name, "rating_split", {"teams_up": sorted(up), "teams_down": sorted(down),
                                                           "ratings": len(rated), "follows_team_lines": bool(lines)},
                               [{"table": "signals", "id": case["turn_id"]}], 0.85 if lines else 0.5))
        return out
