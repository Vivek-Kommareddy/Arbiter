"""Hunter — how far does it reach?

One thumbs-down is a sample from a larger failing region. The Hunter varies the
question four ways (rewording, time window, segment, neighbouring metric),
reruns each variant three times and maps where the failure ends. A variant nobody
can check is not counted: it neither failed nor passed.

It runs after the verdict (FRIDAY's `map_reach`), on a fault that is settled. What it finds goes into the fix, its proof, the
watch and the recalls. It is no evidence about the cause.
"""
from __future__ import annotations

from agents.base import Agent, Ctx, rerun
from agents.repairer import figures
from board.findings import Finding
from core import controls
from core.platform import Variant


class Hunter(Agent):
    name, version = "hunter", "2"
    question = "How far does it reach?"
    KINDS = ["rewording", "time_window", "segment", "neighbor_metric"]

    def run(self, ctx: Ctx) -> list[Finding]:
        ctx = figures.Board(ctx)
        cfg = ctx.cfg
        if not ctx.first("answer_incorrect") and not ctx.failed_turn():
            return [Finding(self.name, "skipped", {"reason": "not_applicable"})]
        blocked = controls.reruns_allowed(ctx.store, cfg)
        if blocked:
            return [Finding(self.name, "skipped", {"reason": blocked})]
        accept_clarification = any(c.get("sub_cause") == "should_have_asked" for c in ctx.all("context_cause"))       # there may be several causes

        # Attention budget: one variant of each kind first, so every round can move the boundary.
        # A question that failed outright has no wrong figure that could spread: all there is to ask is whether it still fails.
        failed_turn = ctx.failed_turn()
        pools = {k: [v for v in ctx.context().variants if v.kind == k] for k in self.KINDS} if not failed_turn else {"original": [Variant("original", ctx.asked().question)]}
        ordered = []
        while any(pools.values()):
            for k in pools:
                if pools[k]:
                    ordered.append(pools[k].pop(0))
        ordered = ordered[: int(cfg.threshold("hunter_max_variants", 24))]

        failing, passing, kinds, assets = {ctx.case["pattern_key"]}, set(), set(), set()
        tested = failed = rounds = stable = 0
        cost, dearest, budget = 0.0, 0.0, min(float(cfg.get("budget.reach_cost_cap", 2.0)), self.limit())
        seen = {ctx.case["pattern_key"]: "fail"}
        size = len(self.KINDS)
        for start in range(0, len(ordered), size):
            if start and controls.reruns_allowed(ctx.store, cfg):      # before the first round it was asked just above
                break
            rounds += 1
            before, had = (frozenset(kinds), len(failing)), tested
            for variant in ordered[start:start + size]:
                expected, spent = None, cost
                if cost + dearest > budget + 1e-9:
                    break
                if not failed_turn:
                    v = ctx.platform.verify(variant.question, ctx.turn["time"])
                    expected, cost = v.value, cost + v.cost
                    if expected is None and not accept_clarification:
                        continue            # nothing to hold the answer against
                r = rerun(ctx, variant.question, expected, "hunt", variant.kind, accept_clarification=accept_clarification)
                cost += r["cost"]
                dearest = max(dearest, cost - spent)
                if r["judge"] == "unknown" and not failed_turn:
                    continue
                tested += 1
                if r["judge"] == "fail":
                    failed += 1
                    failing.add(r["pattern_key"])
                    kinds.add(variant.kind)
                    assets.update(r["assets"])
                    seen[r["pattern_key"]] = "fail"
                elif r["judge"] == "pass" and seen.get(r["pattern_key"]) != "fail":
                    passing.add(r["pattern_key"])
            stable = stable + 1 if (frozenset(kinds), len(failing)) == before else 0
            if stable >= int(cfg.threshold("hunter_stable_rounds", 2)):
                break   # new variants no longer move the boundary
            if tested == had:
                break   # nothing in a whole round could be checked: asking on would only cost
        extra = []
        repeats = any(t.get("name") == "baseline" and t.get("outcome") == "supports" for t in ctx.all("experiment"))
        refused = any(c.get("sub_cause") == "access_gap" for c in ctx.all("context_cause"))
        if tested and not failed and not repeats and (refused or not failed_turn):       # a tool that works again says nothing about who asks
            # Nothing failed under the service identity, and this question was not seen to fail under it either: its access differs from the person's.
            extra.append(Finding(self.name, "identity_differs", {"identity": cfg.get("identities.hunter", "test")}, [], 1.0))
        return extra + [Finding(self.name, "failure_region", {
            "tested": tested, "failed": failed, "failing_keys": sorted(failing), "passing_keys": sorted(passing - failing),
            "failing_kinds": sorted(kinds), "assets": sorted(assets), "rounds": rounds},
            [{"table": "reruns", "id": ctx.case["case_id"]}], 0.8 if tested else 0.4, cost)]
