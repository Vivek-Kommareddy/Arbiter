"""FRIDAY's reasoning: a belief over candidate causes, updated by evidence.

Twelve hypotheses compete for every case: the eight ways the AI can be wrong,
the data being wrong, the belief being wrong, the organization disagreeing, and
nobody being at fault. Each agent is an experiment with a small set of possible
outcomes. A likelihood table says how probable each outcome is under each
hypothesis; Bayes' rule turns outcomes into a posterior.

Two things make this more than bookkeeping:

* **Choosing the next experiment.** Before an agent runs, its expected
  information gain is computed: the entropy of the current belief minus the
  expected entropy after seeing each possible outcome, weighted by how likely
  that outcome is. Experiments are ordered by gain per unit of cost.
* **Learning.** Priors and likelihoods start from design-time defaults and are
  blended with counts from cases a person confirmed (`core/learning.py`), so
  the table drifts toward how this workspace actually fails.

The belief never issues a verdict. Fixed rules do. The belief orders the work,
says when to stop or dig deeper, and flags a case for a person when it
disagrees with the rules.
"""
from __future__ import annotations

import math

from board.schema import SUB_CAUSES

AI = ["ai_wrong:" + s for s in SUB_CAUSES]
HYPOTHESES = AI + ["data_wrong", "belief_wrong", "org_disagrees", "no_fault"]
PRIOR = {**{h: 0.065 for h in AI}, "data_wrong": 0.14, "belief_wrong": 0.10, "org_disagrees": 0.08, "no_fault": 0.16}
PSEUDO = 12.0        # how many confirmed cases the design-time table is worth
EPS = 0.02           # no outcome is ever impossible: a floor keeps one odd finding from zeroing a hypothesis

_g = lambda *subs: ["ai_wrong:" + s for s in subs]  # noqa: E731
WRONG_NUMBER = _g("wrong_source", "wrong_metric_definition", "wrong_time_window", "wrong_agent", "missing_knowledge")
FAILED = _g("access_gap", "tool_error")


def _table(default: float, **groups) -> dict:
    """{hypothesis: probability} from a default and overrides. Keys may be a hypothesis or a group name."""
    named = {"wrong_number": WRONG_NUMBER, "failed": FAILED, "ai": AI}
    out = {h: default for h in HYPOTHESES}
    for key, p in groups.items():
        for h in named.get(key, [key if key in HYPOTHESES else "ai_wrong:" + key]):
            out[h] = p
    return out


# variable → outcome → P(outcome | hypothesis). Each variable's outcomes are exclusive and exhaustive.
LIKELIHOOD: dict[str, dict[str, dict]] = {
    "status": {"failed_access": _table(0.01, access_gap=0.9, tool_error=0.03), "failed_other": _table(0.01, tool_error=0.9, access_gap=0.05),
               "ok": _table(0.98, access_gap=0.05, tool_error=0.07)},
    "verifier": {"incorrect": _table(0.04, wrong_number=0.88, should_have_asked=0.7, data_wrong=0.08),
                 "correct": _table(0.8, wrong_number=0.04, should_have_asked=0.1, failed=0.02, data_wrong=0.8),
                 "unverifiable": _table(0.16, wrong_number=0.08, should_have_asked=0.2, failed=0.94, data_wrong=0.12)},
    "forensic": {"source": _table(0.01, wrong_source=0.8), "measure": _table(0.01, wrong_metric_definition=0.7),
                 "window": _table(0.01, wrong_time_window=0.8), "agent": _table(0.01, wrong_agent=0.8),
                 "none": _table(0.72, wrong_source=0.1, wrong_metric_definition=0.2, wrong_time_window=0.1, wrong_agent=0.1, missing_knowledge=0.75, failed=0.05),
                 "unavailable": _table(0.24, wrong_source=0.08, wrong_metric_definition=0.08, wrong_time_window=0.08, wrong_agent=0.08, failed=0.92)},
    "cause": {**{"cause:" + s: _table(0.01, **{s: 0.8}) for s in SUB_CAUSES},
              "none": _table(0.9, ai=0.12)},
    "source": {"unhealthy": _table(0.05, data_wrong=0.9), "healthy": _table(0.85, data_wrong=0.06, failed=0.3), "unknown": _table(0.10, data_wrong=0.04, failed=0.65)},
    "definitions": {"dual": _table(0.03, org_disagrees=0.75), "single": _table(0.97, org_disagrees=0.25)},
    "expectation": {"stated": _table(0.25, belief_wrong=0.85, data_wrong=0.4), "none": _table(0.75, belief_wrong=0.15, data_wrong=0.6)},
    "split": {"team_lines": _table(0.02, org_disagrees=0.7), "none": _table(0.98, org_disagrees=0.3)},
    "region": {"wide": _table(0.02, wrong_number=0.7, should_have_asked=0.4), "narrow": _table(0.03, wrong_number=0.2, should_have_asked=0.3),
               "clean": _table(0.95, wrong_number=0.1, should_have_asked=0.3)},
    "deep": {**{"supports:" + h: _table(0.02, **{h: 0.6}) for h in HYPOTHESES}, "inconclusive": _table(0.18)},
}
for _outcomes in LIKELIHOOD.values():          # every column is a probability distribution over the variable's outcomes
    for _h in HYPOTHESES:
        _total = sum(t[_h] for t in _outcomes.values())
        for t in _outcomes.values():
            t[_h] = t[_h] / _total
# which agent settles which variables, what it costs in rough units, and what must run first
EXPERIMENTS = {
    "reader": {"variables": ["expectation"], "cost": 0.0, "after": []},
    "forensic": {"variables": ["forensic"], "cost": 0.0, "after": []},
    "tracer": {"variables": ["split"], "cost": 0.0, "after": []},
    "verifier": {"variables": ["verifier"], "cost": 0.1, "after": []},
    "diagnoser": {"variables": ["cause", "source", "definitions"], "cost": 0.6, "after": ["verifier", "forensic"]},
    "hunter": {"variables": ["region"], "cost": 3.5, "after": ["verifier", "diagnoser"]},
    "analyst": {"variables": ["deep"], "cost": 1.2, "after": ["verifier", "diagnoser"]},
}


def observe(findings: list[dict], turn: dict | None = None) -> dict[str, str]:
    """Turn the typed findings on the board into one outcome per variable that has been settled."""
    by: dict[str, dict] = {}
    for f in findings:
        if f["claim"] == "context_cause" and "context_cause" in by and by["context_cause"]["confidence"] > f["confidence"]:
            continue
        by[f["claim"]] = f
    agents = {f["agent"] for f in findings}
    o: dict[str, str] = {}
    if turn is not None:
        status = (turn.get("status") or "ok").lower()
        if status in ("ok", "success", "succeeded", "completed"):
            o["status"] = "ok"
        else:
            o["status"] = "failed_access" if any(w in (turn.get("error") or "").lower() for w in ("permission", "denied", "authori", "forbidden", "privilege")) else "failed_other"
    for claim, outcome in (("answer_incorrect", "incorrect"), ("answer_correct", "correct"), ("answer_unverifiable", "unverifiable")):
        if claim in by:
            o["verifier"] = outcome
    if "sql_diff" in by:
        kind = by["sql_diff"]["value"].get("kind")
        o["forensic"] = kind if kind in LIKELIHOOD["forensic"] else "none"
    elif "sql_unavailable" in by or ("forensic" in agents):
        o["forensic"] = "unavailable"
    if "diagnoser" in agents:
        o["cause"] = "cause:" + by["context_cause"]["value"]["sub_cause"] if "context_cause" in by and by["context_cause"]["value"].get("sub_cause") in SUB_CAUSES else "none"
        o["source"] = "unhealthy" if "source_unhealthy" in by else "healthy" if "source_healthy" in by else "unknown"
        o["definitions"] = "dual" if "dual_definition" in by else "single"
    if "reader" in agents:
        exp = (by.get("stated_expectation") or {}).get("value", {})
        o["expectation"] = "stated" if exp.get("direction") in ("higher", "lower", "different") else "none"
    if "tracer" in agents:
        o["split"] = "team_lines" if (by.get("rating_split") or {}).get("value", {}).get("follows_team_lines") else "none"
    if "failure_region" in by:
        v = by["failure_region"]["value"]
        failed, tested = v.get("failed") or 0, v.get("tested") or 0
        o["region"] = "clean" if not failed else "wide" if failed >= 3 and failed >= 0.4 * max(tested, 1) else "narrow"
    deep = [f for f in findings if f["claim"] == "deep_dive" and f["value"].get("outcome") == "supports" and f["value"].get("hypothesis") in HYPOTHESES]
    if deep:
        o["deep"] = "supports:" + sorted(deep, key=lambda f: f["value"].get("rank") or 9)[0]["value"]["hypothesis"]
    elif "analyst" in agents and any(f["claim"] == "deep_dive" for f in findings):
        o["deep"] = "inconclusive"
    return o


class Belief:
    """A posterior over the hypotheses. `learned` holds counts from confirmed cases (see core/learning.py)."""

    def __init__(self, learned: dict | None = None, domain: str | None = None):
        self.learned = learned or {}
        prior = dict(PRIOR)
        counts = (self.learned.get("prior") or {}).get(domain or "") or (self.learned.get("prior") or {}).get("*") or {}
        total = sum(counts.values())
        if total:
            prior = {h: (PRIOR[h] * PSEUDO + counts.get(h, 0)) / (PSEUDO + total) for h in HYPOTHESES}
        self.prior = _normal(prior)
        self.p = dict(self.prior)
        self.seen: dict[str, str] = {}

    def likelihood(self, variable: str, outcome: str, h: str) -> float:
        base = LIKELIHOOD[variable].get(outcome, {}).get(h, EPS)
        c = ((self.learned.get("likelihood") or {}).get(variable) or {})
        n = sum((c.get(o) or {}).get(h, 0) for o in c)
        if n:
            base = (base * PSEUDO + (c.get(outcome) or {}).get(h, 0)) / (PSEUDO + n)
        return max(EPS, min(1 - EPS, base))

    def update(self, outcomes: dict[str, str]) -> "Belief":
        for variable, outcome in outcomes.items():
            if variable not in LIKELIHOOD or self.seen.get(variable) == outcome:
                continue
            if variable in self.seen:      # an agent ran again: start over from the prior and replay
                seen = {**self.seen, variable: outcome}
                self.p, self.seen = dict(self.prior), {}
                return self.update(seen)
            self.p = _normal({h: self.p[h] * self.likelihood(variable, outcome, h) for h in HYPOTHESES})
            self.seen[variable] = outcome
        return self

    def entropy(self, p: dict | None = None) -> float:
        p = p or self.p
        return -sum(v * math.log2(v) for v in p.values() if v > 0)

    def ranked(self) -> list[tuple[str, float]]:
        return sorted(self.p.items(), key=lambda kv: -kv[1])

    def gain(self, agent: str) -> float:
        """Expected information gain, in bits, of running this agent now."""
        open_vars = [v for v in EXPERIMENTS[agent]["variables"] if v not in self.seen]
        if not open_vars:
            return 0.0
        before, p, total = self.entropy(), dict(self.p), 0.0
        for variable in open_vars:     # variables an agent settles are treated one after another
            expected = 0.0
            for outcome in LIKELIHOOD[variable]:
                joint = {h: p[h] * self.likelihood(variable, outcome, h) for h in HYPOTHESES}
                mass = sum(joint.values())
                if mass > 0:
                    expected += mass * self.entropy(_normal(joint))
            total += max(0.0, self.entropy(p) - expected)
        return round(min(total, before), 4)

    def separates(self, alternative: str, leader: str) -> tuple[str, str, float] | None:
        """The observed outcome that most favours the leader over an alternative: (variable, outcome, log-odds)."""
        best = None
        for variable, outcome in self.seen.items():
            ratio = math.log2(self.likelihood(variable, outcome, leader) / self.likelihood(variable, outcome, alternative))
            if best is None or ratio > best[2]:
                best = (variable, outcome, round(ratio, 3))
        return best

    def would_separate(self, alternative: str, leader: str) -> str | None:
        """The unrun agent whose outcome would best tell the two apart."""
        best, score = None, 0.2
        for agent, spec in EXPERIMENTS.items():
            for variable in spec["variables"]:
                if variable in self.seen:
                    continue
                d = sum(abs(LIKELIHOOD[variable][o][leader] - LIKELIHOOD[variable][o][alternative]) for o in LIKELIHOOD[variable]) / 2
                if d > score:
                    best, score = agent, d
        return best


def _normal(p: dict) -> dict:
    total = sum(p.values()) or 1.0
    return {h: v / total for h, v in p.items()}


def verdict_of(h: str) -> tuple[str, str | None]:
    if h.startswith("ai_wrong:"):
        return "ai_wrong", h.split(":", 1)[1]
    return ("unresolved", None) if h == "no_fault" else (h, None)


def hypothesis_of(verdict: str, sub_cause: str | None) -> str:
    if verdict == "ai_wrong":
        return "ai_wrong:" + sub_cause if sub_cause in SUB_CAUSES else "ai_wrong:missing_knowledge"
    return "no_fault" if verdict == "unresolved" else verdict
