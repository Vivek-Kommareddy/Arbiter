"""Repairer: which single change to the query gives the right figure?

It takes the statement Genie One ran, puts one clause at a time back to the certified form, and asks the certified source
for the figure each time (figures.py). Then it splits the gap between the answer and the certified figure into parts.

- `minimal_repair`, one for each clause that differs: the figure with only that clause put right, and whether it is the
  certified figure. `alternatives` counts how many of the single changes give it. When two do, neither is the cause: the
  figures of a small table often agree by chance.
- `gap_part`: the share of each clause in the gap. The order in which clauses are put right changes what each seems to
  explain, so a share is the average over every order (a Shapley value), and the shares add up to the gap.
- `unexplained`: what is left when the statement is run as written on the certified source. It is always stated. A wrong
  table, a changed unit, a limit, a row filter all end up here, because no certified figure can show them.
- `no_single_repair`: no single change gives the figure, and the changes together do not account for the gap either.

It finds what would put the figure right. It does not say what is wrong: that is the Diagnoser's to say.
"""
from __future__ import annotations

from itertools import combinations
from math import factorial

from agents.base import Agent, Ctx, trial
from agents.repairer import figures
from board.findings import Finding

BUDGET, SMALL = 1.0, 0.05            # what one case may cost; the share of the gap that may stay unexplained


class Repairer(Agent):
    name, version = "repairer", "1"
    question = "Which single change to the query gives the right figure?"

    def run(self, ctx: Ctx) -> list[Finding]:
        wrong = ctx.first("answer_incorrect")
        if not wrong or ctx.failed_turn() or wrong.get("answer_value") is None:
            return [Finding(self.name, "skipped", {"reason": "not_applicable"})]
        ev = [{"table": "turns", "id": ctx.turn["turn_id"]}]
        r = figures.read(ctx)
        bench, tol = figures.Bench(ctx, r, BUDGET), ctx.cfg.threshold("judge_tolerance", 0.02)
        answer, verified = wrong["answer_value"], wrong.get("verified_value")
        target = bench.value(bench.mix()) if r.route else None
        if target is None:          # no certified query to put the clauses into
            out = [Finding(self.name, "could_not_check", {"what": "route", "reason": "malformed" if bench.asked else "not_configured"}, ev, 0.9)]
        elif figures.same(target, answer, tol):       # the certified source gives the answer: there is no gap, and the checker's figure is the odd one
            out = [trial("clause_repair", "refutes", "", r.route.source, ev, value=target, compared_with=verified)]
        else:
            figures.settle(bench, answer, tol)
            figures.settle_share(bench, verified)
            out = self._repairs(r, bench, answer, target, tol, ev)
            if verified is not None and not figures.same(target, verified, tol):
                out.append(trial("clause_repair", "inconclusive", "", r.route.source, ev, value=target, compared_with=verified))
        out[0].cost = bench.cost
        return out + figures.gaps(ctx)

    def _repairs(self, r, bench, answer: float, target: float, tol: float, ev: list) -> list[Finding]:
        changed, proven = r.changed(), r.differ()
        what = ("aggregate", "measure") if "aggregate" in proven and ("measure" not in proven or r.counted()) else ("measure", "aggregate")      # the column and how it is added up are put right together
        parts = [tuple(c for c in what if c in changed), *((c,) for c in changed if c not in what)]
        parts = [p for p in parts if p]
        worth = lambda some: bench.value(bench.mix([c for p in parts if p in some for c in p]))  # noqa: E731
        whole = worth(parts) if r.value else None       # everything as the statement has it, on the certified source
        rebuilt = whole is not None
        if not rebuilt:             # part of the statement is not in the closed form: it cannot be rebuilt, so nothing can be undone in it
            parts, whole = [], target
        left = answer - whole
        out, tried = [], []
        for p in parts:
            v = worth([q for q in parts if q != p])
            if v is not None:
                tried.append((p[0], v + left, figures.same(v + left, target, tol)))
        if rebuilt and r.used.get("source") and r.elsewhere():
            tried.append(("source", whole, figures.same(whole, target, tol)))
        hits = [c for c, _, hit in tried if hit]
        for c, v, hit in tried:
            out.append(Finding(self.name, "minimal_repair", {"clause": c, "matches": hit, "value": round(v, 4), "target": target, "alternatives": len(hits)}, ev, 0.85))
        gap = answer - target
        for c, v in self._shares(parts, worth, target, whole):
            out.append(Finding(self.name, "gap_part", {"part": c, "share": round(v / gap, 4), "value": round(v, 4)}, ev, 0.85))
        out.append(Finding(self.name, "gap_part", {"part": "unexplained", "share": round(left / gap, 4), "value": round(left, 4)}, ev, 0.85))
        if not hits and abs(left / gap) > SMALL:
            out.append(Finding(self.name, "no_single_repair", {"tried": len(tried)}, ev, 0.8))
        return out

    @staticmethod
    def _shares(parts: list, worth, target: float, whole: float) -> list[tuple[str, float]]:
        """What each clause adds to the gap, averaged over every order of putting them right. Where that asks for too many
        figures, one fixed order. Either way the parts add up to `whole - target`."""
        n = len(parts)
        if n <= 3:
            v = {some: worth(list(some)) for k in range(n + 1) for some in combinations(parts, k)}
            if None not in v.values():
                out = []
                for p in parts:
                    rest = [q for q in parts if q != p]
                    out.append((p[0], sum(factorial(k) * factorial(n - k - 1) / factorial(n) * (v[tuple(q for q in parts if q == p or q in some)] - v[some])
                                          for k in range(n) for some in combinations(rest, k))))
                return out
        out, before, held = [], target, []
        for p in parts:
            held.append(p)
            now = whole if len(held) == n else worth(held)
            if now is None:
                continue            # this step could not be asked for: the next one carries its share
            out.append((p[0], now - before))
            before = now
        return out
