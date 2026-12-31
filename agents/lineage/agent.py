"""Lineage: were the tables behind the answer sound when it was given?

Checks every cited table for freshness, quality and a change just before the
turn. It looks at the cited tables only: what feeds them, what kind of change it
was and whether it moved the figure are not checked yet, so `material` stays unset.
"""
from __future__ import annotations

from agents.base import Agent, Ctx, trial
from board.findings import Finding


class Lineage(Agent):
    name, version = "lineage", "1"
    question = "Were the tables behind the answer sound?"

    def run(self, ctx: Ctx) -> list[Finding]:
        turn, out, healthy = ctx.turn, [], []
        ev = [{"table": "turns", "id": turn["turn_id"]}]
        for asset in turn.get("cited_assets") or []:
            h = ctx.platform.asset_health(asset, turn["time"])
            if not h.known or h.asset_type == "agent":
                continue
            if h.fresh is False:
                out.append(Finding(self.name, "source_unhealthy", {"asset": asset, "check": "freshness", "age_hours": h.age_hours}, ev, 0.9))
            elif h.quality_ok is False:
                out.append(Finding(self.name, "source_unhealthy", {"asset": asset, "check": "quality", "age_hours": h.age_hours}, ev, 0.85))
            elif h.changed_hours_before is not None and h.changed_hours_before <= ctx.cfg.threshold("changed_just_before_hours", 24):
                out.append(Finding(self.name, "source_unhealthy", {"asset": asset, "check": "changed_just_before", "age_hours": h.changed_hours_before}, ev, 0.8))
            else:
                healthy.append(asset)
        if not out and not healthy:
            return [Finding(self.name, "skipped", {"reason": "not_applicable"})]       # no cited table whose state is known
        bad = out[0] if out else None
        if not bad:
            out.append(Finding(self.name, "source_healthy", {"assets": healthy}, ev, 0.85))
        out.append(trial("source_health", "supports" if bad else "refutes", "data_wrong", bad.value["asset"] if bad else healthy[0], ev,
                         value=bad.value.get("age_hours") if bad else None))
        return out
