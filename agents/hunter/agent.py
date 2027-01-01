"""Hunter — how far does it reach?

One thumbs-down is a sample from a larger failing region. The Hunter varies the
question four ways (rewording, time window, segment, neighbouring metric),
reruns each variant three times and maps where the failure ends. A variant nobody
can check is not counted: it neither failed nor passed.
"""
from __future__ import annotations

from agents.base import Agent, Ctx, rerun
from agents.repairer import figures
from board.findings import Finding
from core import controls

BUDGET = 5.8                 # what one map may cost; the charter allows 6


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
        pools = {k: [v for v in ctx.context().variants if v.kind == k] for k in self.KINDS}
        ordered = []
        while any(pools.values()):
            for k in self.KINDS:
                if pools[k]:
                    ordered.append(pools[k].pop(0))
        ordered = ordered[: int(cfg.threshold("hunter_max_variants", 24))]

        failing, passing, kinds, assets = {ctx.case["pattern_key"]}, set(), set(), set()
        tested = failed = rounds = stable = 0
        cost, dearest = 0.0, 0.0
        seen = {ctx.case["pattern_key"]: "fail"}
        size = len(self.KINDS)
        for start in range(0, len(ordered), size):
            if start and controls.reruns_allowed(ctx.store, cfg):      # before the first round it was asked just above
                break
            rounds += 1
            before = (frozenset(kinds), len(failing))
            for variant in ordered[start:start + size]:
                expected, spent = None, cost
                if cost + dearest > BUDGET:
                    break
                if not ctx.failed_turn():
                    v = ctx.platform.verify(variant.question, ctx.turn["time"])
                    expected, cost = v.value, cost + v.cost
                    if expected is None and not accept_clarification:
                        continue            # nothing to hold the answer against
                r = rerun(ctx, variant.question, expected, "hunt", variant.kind, accept_clarification=accept_clarification)
                cost += r["cost"]
                dearest = max(dearest, cost - spent)
                if r["judge"] == "unknown" and not ctx.failed_turn():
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
        extra = []
        repeats = any(t.get("name") == "baseline" and t.get("outcome") == "supports" for t in ctx.all("experiment"))
        if tested and not failed and not repeats:
            # Nothing failed under the service identity, and this question was not seen to fail under it either: its access differs from the person's.
            extra.append(Finding(self.name, "identity_differs", {"identity": cfg.get("identities.hunter", "test")}, [], 1.0))
        return extra + [Finding(self.name, "failure_region", {
            "tested": tested, "failed": failed, "failing_keys": sorted(failing), "passing_keys": sorted(passing - failing),
            "failing_kinds": sorted(kinds), "assets": sorted(assets), "rounds": rounds},
            [{"table": "reruns", "id": ctx.case["case_id"]}], 0.8 if tested else 0.4, cost)]
