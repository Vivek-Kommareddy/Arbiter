"""FRIDAY's reasoning: a belief over candidate causes, updated by evidence.

Eighteen hypotheses compete for every case: the thirteen ways the AI can be
wrong, the data being wrong, the belief being wrong, the organization
disagreeing, nobody being at fault, and a cause that is not on this list
(`unmodelled`, which gains whenever the evidence suits no other). Each agent is an experiment with a small set of possible
outcomes. A likelihood table says how probable each outcome is under each
hypothesis; Bayes' rule turns outcomes into a posterior.

Two things make this more than bookkeeping:

* **Choosing the next experiment.** Before an agent runs, its expected
  information gain is computed: the entropy of the current belief minus the
  expected entropy after seeing each possible outcome, weighted by how likely
  that outcome is. Experiments are ordered by gain per unit of cost.
* **Learning.** Priors and likelihoods start from design-time defaults and are
  blended with counts from cases a person confirmed (`core/learning.py`), so
  the table drifts toward how this workspace actually fails. A prior goes from
  the design table to the workspace's other areas to the area itself, each step
  moved by its own counts, so one local case cannot erase shared experience.

The belief never issues a verdict. Fixed rules do. The belief orders the work,
says when to stop or dig deeper, and flags a case for a person when it
disagrees with the rules.
"""
from __future__ import annotations

import copy
import math

from board.schema import CORE_SUB_CAUSES, PROPOSED_SUB_CAUSES, SUB_CAUSES

AI = ["ai_wrong:" + s for s in SUB_CAUSES]
HYPOTHESES = AI + ["data_wrong", "belief_wrong", "org_disagrees", "no_fault", "unmodelled"]
# Every number in this file is a design-time estimate, not a measurement. Confirmed cases move it (core/learning.py).
PRIOR = {**{h: 0.04 for h in AI}, "data_wrong": 0.13, "belief_wrong": 0.09, "org_disagrees": 0.08, "no_fault": 0.13, "unmodelled": 0.05}
PSEUDO = 12.0        # how many confirmed cases the design-time table is worth
WORTH = 20.0         # how many confirmed cases a prior is worth to the next, more local one: a single case moves no prior by five points
EPS = 0.02           # no outcome is ever impossible: a floor keeps one odd finding from zeroing a hypothesis

_g = lambda *subs: ["ai_wrong:" + s for s in subs]  # noqa: E731
WRONG_NUMBER = _g("wrong_source", "wrong_metric_definition", "wrong_time_window", "wrong_agent", "missing_knowledge",
                  "wrong_join_grain", "wrong_filter", "wrong_aggregation", "lost_context")
FAILED = _g("access_gap", "tool_error")


def _table(default: float, **groups) -> dict:
    """{hypothesis: probability} from a default and overrides. Keys may be a hypothesis or a group name."""
    named = {"wrong_number": WRONG_NUMBER, "failed": FAILED, "ai": AI}
    out = {h: default for h in HYPOTHESES}
    for key, p in groups.items():
        for h in named.get(key, [key if key in HYPOTHESES else "ai_wrong:" + key]):
            out[h] = p
    return out


def _rest(*tables: dict) -> dict:
    """What is left once the named outcomes are set: the ordinary outcome of a variable that seldom says anything."""
    return {h: max(EPS, 1.0 - sum(t[h] for t in tables)) for h in HYPOTHESES}


def _two(name: str, other: str, table: dict) -> dict:
    return {name: table, other: _rest(table)}


REPAIRS = {"window": "wrong_time_window", "filter": "wrong_filter", "measure": "wrong_metric_definition", "aggregate": "wrong_aggregation",
           "join": "wrong_join_grain", "source": "wrong_source"}
_lost, _over, _ask = _table(0.02, lost_context=0.5), _table(0.02, lost_context=0.4), _table(0.04, should_have_asked=0.6)
_answer, _check = _table(0.05, wrong_number=0.4), _table(0.03, no_fault=0.2, unmodelled=0.2)
_repairs = {"supports:" + clause: _table(0.02, **{sub: 0.6}) for clause, sub in REPAIRS.items()}
_no_repair = _table(0.2, unmodelled=0.6, wrong_source=0.4)
_holds = _table(0.45)

# variable → outcome → P(outcome | hypothesis). Each variable's outcomes are exclusive and exhaustive.
LIKELIHOOD: dict[str, dict[str, dict]] = {
    "status": {"failed_access": _table(0.01, access_gap=0.9, tool_error=0.03), "failed_other": _table(0.01, tool_error=0.9, access_gap=0.05),
               "ok": _table(0.98, access_gap=0.05, tool_error=0.07)},
    "context": {"lost": _lost, "overcarried": _over, "ambiguous": _ask, "clear": _rest(_lost, _over, _ask)},
    # "unknown" weighs the same under every cause: a workspace that hides its policies says nothing about a case
    "visibility": {"scoped": _table(0.05, no_fault=0.3), "full": _table(0.65, no_fault=0.4), "unknown": _table(0.30)},
    "verifier": {"incorrect": _table(0.04, wrong_number=0.88, should_have_asked=0.7, data_wrong=0.08, presentation_error=0.6),
                 "correct": _table(0.8, wrong_number=0.04, should_have_asked=0.1, failed=0.02, data_wrong=0.8, presentation_error=0.3),
                 "unverifiable": _table(0.16, wrong_number=0.08, should_have_asked=0.2, failed=0.94, data_wrong=0.12)},
    "units": _two("scale", "none", _table(0.02, presentation_error=0.85)),
    "forensic": {"source": _table(0.01, wrong_source=0.8), "measure": _table(0.01, wrong_metric_definition=0.7),
                 "window": _table(0.01, wrong_time_window=0.8, lost_context=0.3), "agent": _table(0.01, wrong_agent=0.8),
                 "aggregate": _table(0.01, wrong_aggregation=0.8), "filter": _table(0.01, wrong_filter=0.8, lost_context=0.3),
                 "join": _table(0.01, wrong_join_grain=0.7), "unclear": _table(0.15),
                 "none": _table(0.72, wrong_source=0.1, wrong_metric_definition=0.2, wrong_time_window=0.1, wrong_agent=0.1, missing_knowledge=0.75, failed=0.05,
                                wrong_aggregation=0.1, wrong_filter=0.1, wrong_join_grain=0.2, lost_context=0.2),
                 "unavailable": _table(0.24, wrong_source=0.08, wrong_metric_definition=0.08, wrong_time_window=0.08, wrong_agent=0.08, failed=0.92,
                                       wrong_aggregation=0.08, wrong_filter=0.08, wrong_join_grain=0.08, lost_context=0.08)},
    # The five proposed causes are seldom named: until they are approved the Diagnoser reports an observation instead.
    "cause": {**{"cause:" + s: _table(0.01, **{s: 0.8 if s in CORE_SUB_CAUSES else 0.25}) for s in SUB_CAUSES},
              "none": _table(0.9, ai=0.12, **{s: 0.65 for s in PROPOSED_SUB_CAUSES})},
    "source": {"unhealthy": _table(0.05, data_wrong=0.9), "healthy": _table(0.85, data_wrong=0.06, failed=0.3), "unknown": _table(0.10, data_wrong=0.04, failed=0.65)},
    "definitions": {"dual": _table(0.03, org_disagrees=0.75), "single": _table(0.97, org_disagrees=0.25)},
    "definition": _two("other", "default_or_none", _table(0.02, org_disagrees=0.5)),
    "reconcile": {"answer_side": _answer, "check_side": _check, "holds": _holds, "untested": _rest(_answer, _check, _holds)},
    "expectation": {"stated": _table(0.25, belief_wrong=0.85, data_wrong=0.4), "none": _table(0.75, belief_wrong=0.15, data_wrong=0.6)},
    "split": {"team_lines": _table(0.02, org_disagrees=0.7), "none": _table(0.98, org_disagrees=0.3)},
    "region": {"wide": _table(0.02, wrong_number=0.7, should_have_asked=0.4), "narrow": _table(0.03, wrong_number=0.2, should_have_asked=0.3),
               "clean": _table(0.95, wrong_number=0.1, should_have_asked=0.3)},
    "repair": {**_repairs, "none_match": _no_repair, "untested": _rest(*_repairs.values(), _no_repair)},
    "variation": _two("intermittent", "steady", _table(0.10, unmodelled=0.4, no_fault=0.3)),
    "deep": {**{"supports:" + h: _table(0.02, **{h: 0.6}) for h in HYPOTHESES if h != "unmodelled"}, "inconclusive": _table(0.18)},
}
_SAID_UNMODELLED = ("reconcile", "repair", "variation")      # where the table above gives `unmodelled` its own number
for _v, _outcomes in LIKELIHOOD.items():          # every column is a probability distribution over the variable's outcomes
    for _h in HYPOTHESES:
        _total = sum(t[_h] for t in _outcomes.values())
        for t in _outcomes.values():
            t[_h] = t[_h] / _total
            if _h == "unmodelled" and _v not in _SAID_UNMODELLED:      # halfway to "anything can happen": improbable evidence raises it
                t[_h] = (t[_h] + 1 / len(_outcomes)) / 2
# which agent settles which variables, what it costs in rough units, and what must run first
EXPERIMENTS = {
    "context_keeper": {"variables": ["context"], "cost": 0.0, "after": []},
    "access_steward": {"variables": ["visibility"], "cost": 0.0, "after": []},
    "forensic": {"variables": ["forensic"], "cost": 0.0, "after": ["context_keeper"]},
    "reader": {"variables": ["expectation"], "cost": 0.0, "after": []},
    "tracer": {"variables": ["split"], "cost": 0.0, "after": []},
    "verifier": {"variables": ["verifier", "units"], "cost": 0.1, "after": ["context_keeper"]},
    "lineage": {"variables": ["source"], "cost": 0.0, "after": []},
    "reconciler": {"variables": ["definitions", "definition", "reconcile"], "cost": 0.4, "after": ["verifier", "forensic"]},
    "diagnoser": {"variables": ["cause", "variation"], "cost": 0.6, "after": ["verifier", "forensic", "lineage"]},
    "repairer": {"variables": ["repair"], "cost": 0.6, "after": ["diagnoser", "access_steward"]},
    "sceptic": {"variables": [], "cost": 0.3, "after": ["repairer"]},       # it tests the leading cause and is never evidence for one
    "analyst": {"variables": ["deep"], "cost": 1.2, "after": ["repairer"]},
    "hunter": {"variables": ["region"], "cost": 3.5, "after": ["diagnoser"]},
}
# Experiments that only read another finding again. A cause they name says nothing the board did not say already.
READ_OFF = {"sql_forensics": "sql_forensics", "status": "status", "deep_dive": "deep_dive"}
SQL_CAUSES = {"source": "wrong_source", "measure": "wrong_metric_definition", "window": "wrong_time_window", "agent": "wrong_agent", "aggregate": "wrong_aggregation",
              "segment": "wrong_filter", "extra_filter": "wrong_filter", "missing_filter": "wrong_filter", "fan_out": "wrong_join_grain", "grain": "wrong_join_grain"}
# Agents that came after the Diagnoser stopped checking tables and definitions. A board with none of them is an older one.
SINCE_SPLIT = {"context_keeper", "access_steward", "lineage", "reconciler", "repairer", "sceptic"}
SQL_KINDS = {"segment": "filter", "extra_filter": "filter", "missing_filter": "filter", "fan_out": "join", "grain": "join", "partial_rows": "unclear"}


def standing(cause: dict, confidence: float) -> tuple:
    """Which of two named causes stands first, the greater one. The surer one, then the one that was shown over the one that was guessed, then the
    fixed order of `board/schema.py`. Which agent happened to post last must not decide what a verdict says."""
    sub = cause.get("sub_cause")
    return confidence, {"experiment": 2, None: 1}.get(cause.get("basis"), 0), -SUB_CAUSES.index(sub) if sub in SUB_CAUSES else -len(SUB_CAUSES), str(cause.get("asset") or "")


def observe(findings: list[dict], turn: dict | None = None) -> dict[str, str]:
    """Turn the typed findings on the board into one outcome per variable that has been settled.

    A variable is settled only by evidence. An agent that did not run, or could not look, leaves it open: what it did
    see still counts, what it did not say means nothing.
    Evidence counts once: a cause that was read off another finding, and a check that reuses the checker's
    figure, add nothing here, because what they rest on is already counted."""
    by: dict[str, dict] = {}
    for f in findings:
        if f["claim"] == "context_cause" and "context_cause" in by and standing(by["context_cause"]["value"] or {}, by["context_cause"]["confidence"]) > standing(f["value"] or {}, f["confidence"]):
            continue
        by[f["claim"]] = f
    present = {f["agent"] for f in findings}
    # From these agents silence is an answer too: they looked, and had nothing to report. "Not applicable" is such an answer.
    agents = present - {f["agent"] for f in findings if f["claim"] == "could_not_check" or (f["claim"] == "skipped" and f["value"].get("reason") != "not_applicable")
                        or (f["claim"] == "source_unknown" and f["value"].get("reason") in ("unreachable", "no_access"))}
    val = lambda claim: (by.get(claim) or {}).get("value") or {}  # noqa: E731
    o: dict[str, str] = {}
    if turn is not None:
        status = (turn.get("status") or "ok").lower()
        if status in ("ok", "success", "succeeded", "completed"):
            o["status"] = "ok"
        else:
            o["status"] = "failed_access" if any(w in (turn.get("error") or "").lower() for w in ("permission", "denied", "authori", "forbidden", "privilege")) else "failed_other"
    for claim, outcome in (("context_lost", "lost"), ("context_overcarried", "overcarried"), ("ambiguous_slot", "ambiguous"), ("resolved_request", "clear")):
        if claim in by:
            o["context"] = outcome
            break
    for claim, outcome in (("visibility_scoped", "scoped"), ("visibility_unknown", "unknown"), ("visibility_full", "full")):
        if claim in by:
            o["visibility"] = outcome
            break
    for claim, outcome in (("answer_incorrect", "incorrect"), ("answer_correct", "correct"), ("answer_unverifiable", "unverifiable")):
        if claim in by:
            o["verifier"] = outcome
    if "unit_or_scale_mismatch" in by:
        o["units"] = "scale"
    elif val("answer_correct").get("unit") or val("answer_incorrect").get("unit"):       # the units were compared and agree
        o["units"] = "none"
    if "sql_diff" in by:
        kind = by["sql_diff"]["value"].get("kind")
        kind = SQL_KINDS.get(kind, kind)
        o["forensic"] = kind if kind in LIKELIHOOD["forensic"] else "none"
    elif "sql_unavailable" in by or ("forensic" in agents):
        o["forensic"] = "unavailable"
    if "diagnoser" in present:
        c = val("context_cause")
        if c.get("sub_cause") in SUB_CAUSES:
            if (c.get("derived_from") or READ_OFF.get(c.get("experiment"), "none")) == "none":
                o["cause"] = "cause:" + c["sub_cause"]
        elif "diagnoser" in agents:
            o["cause"] = "none"
        if "intermittent" in by:
            o["variation"] = "intermittent"
        elif any(f["claim"] == "experiment" and f["value"].get("name") == "rate_comparison" for f in findings):
            o["variation"] = "steady"
    # A board from before Lineage and the Reconciler existed has only the Diagnoser, which did their work.
    before_split = "diagnoser" in agents and not present & SINCE_SPLIT
    if "source_unhealthy" in by or "source_healthy" in by:
        o["source"] = "unhealthy" if "source_unhealthy" in by else "healthy"
    elif "lineage" in agents or before_split:
        o["source"] = "unknown"
    if "dual_definition" in by:
        o["definitions"] = "dual"
    elif "reconciler" in agents or before_split:
        o["definitions"] = "single"
    match = [f["value"] for f in findings if f["claim"] == "definition_match"]
    if match:
        o["definition"] = "other" if other_definition(match) else "default_or_none"
    sides = {f["value"].get("side") for f in findings if f["claim"] == "does_not_reconcile"}
    if sides:
        o["reconcile"] = "check_side" if sides == {"verified"} else "answer_side" if sides == {"answer"} else "untested"
    elif "reconciles" in by:
        o["reconcile"] = "holds"
    repairs = {f["value"].get("clause") for f in findings if f["claim"] == "minimal_repair" and f["value"].get("matches")}
    if len(repairs) == 1 and (val("minimal_repair").get("alternatives") or 0) < 2:       # two repairs that both fit support neither
        o["repair"] = "supports:" + repairs.pop()
    elif "no_single_repair" in by and not repairs:
        o["repair"] = "none_match"
    if o.get("definition") == "other" and o.get("repair") in ("supports:measure", "supports:aggregate"):
        o["repair"] = "untested"      # the answer is another certified definition's figure: that putting the measure back gives the default one is the same fact again
    if val("stated_expectation").get("direction") in ("higher", "lower", "different"):
        o["expectation"] = "stated"
    elif "reader" in agents:
        o["expectation"] = "none"
    if val("rating_split").get("follows_team_lines"):
        o["split"] = "team_lines"
    elif "tracer" in agents or "rating_split" in by:
        o["split"] = "none"
    if "failure_region" in by and set(val("failure_region").get("failing_kinds") or []) != {"rewording"}:      # the same question in other words
        v = by["failure_region"]["value"]                                                                      # repeats the checker's figure
        failed, tested = v.get("failed") or 0, v.get("tested") or 0
        o["region"] = "clean" if not failed else "wide" if failed >= 3 and failed >= 0.4 * max(tested, 1) else "narrow"
    dives = [f["value"] for f in findings if f["claim"] == "deep_dive"]
    deep = [v for v in dives if v.get("outcome") == "supports" and "supports:" + str(v.get("hypothesis")) in LIKELIHOOD["deep"] and v.get("probe") != "recompute"]
    if deep:
        o["deep"] = "supports:" + sorted(deep, key=lambda v: v.get("rank") or 9)[0]["hypothesis"]
    elif any(v.get("outcome") != "supports" for v in dives):
        o["deep"] = "inconclusive"
    return o


def other_definition(matches: list[dict]) -> bool:
    """The answer agrees with a certified definition that is not the default one, and not with the default."""
    return any(m.get("matches") and not m.get("is_default") for m in matches) and not any(m.get("matches") and m.get("is_default") for m in matches)


class Belief:
    """A posterior over the hypotheses. `learned` holds counts from confirmed cases (see core/learning.py)."""

    def __init__(self, learned: dict | None = None, domain: str | None = None):
        self.learned = learned or {}
        counts = self.learned.get("prior") or {}
        here = counts.get(domain or "") or {} if domain != "*" else {}
        elsewhere = {h: max(0, n - here.get(h, 0)) for h, n in (counts.get("*") or {}).items()}      # "*" counts every case, this area's too
        self.prior = _normal(_moved(_moved(PRIOR, elsewhere), here))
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

    def with_more(self, outcomes: dict[str, str]) -> "Belief":
        """What this belief would become with these outcomes. It stays as it is itself."""
        other = copy.copy(self)
        other.p, other.seen = dict(self.p), dict(self.seen)
        return other.update(outcomes)

    def entropy(self, p: dict | None = None) -> float:
        p = p or self.p
        return -sum(v * math.log2(v) for v in p.values() if v > 0)

    def ranked(self) -> list[tuple[str, float]]:
        return sorted(self.p.items(), key=lambda kv: -kv[1])

    def gain(self, agent: str) -> float:
        """Expected information gain, in bits, of running this agent now. An agent runs once: when any of its variables
        is settled it has had its say, and what it left open it could not settle."""
        open_vars = EXPERIMENTS[agent]["variables"]
        if not open_vars or any(v in self.seen for v in open_vars):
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

    def would_separate(self, alternative: str, leader: str, agents=None) -> str | None:
        """The unrun agent whose outcome would best tell the two apart, among `agents` when given."""
        best, score = None, 0.2
        for agent, spec in EXPERIMENTS.items():
            if agents is not None and agent not in agents:
                continue
            for variable in spec["variables"]:
                if variable in self.seen:
                    continue
                d = sum(abs(LIKELIHOOD[variable][o][leader] - LIKELIHOOD[variable][o][alternative]) for o in LIKELIHOOD[variable]) / 2
                if d > score:
                    best, score = agent, d
        return best


def _moved(prior: dict, counts: dict) -> dict:
    total = sum(counts.get(h, 0) for h in HYPOTHESES)
    return {h: (prior[h] * WORTH + counts.get(h, 0)) / (WORTH + total) for h in HYPOTHESES}


def _normal(p: dict) -> dict:
    total = sum(p.values()) or 1.0
    return {h: v / total for h, v in p.items()}


def verdict_of(h: str) -> tuple[str, str | None]:
    if h.startswith("ai_wrong:"):
        return "ai_wrong", h.split(":", 1)[1]
    return ("unresolved", None) if h in ("no_fault", "unmodelled") else (h, None)


def hypothesis_of(verdict: str, sub_cause: str | None) -> str:
    if verdict == "ai_wrong":
        return "ai_wrong:" + sub_cause if sub_cause in SUB_CAUSES else "ai_wrong:missing_knowledge"
    return "no_fault" if verdict == "unresolved" else verdict


def said_by_rules(verdict: str, sub_cause: str | None) -> str:
    """What a verdict says, for the record. A verdict that could not tell says `unresolved`, which is not "nobody was at fault"."""
    return verdict if verdict == "unresolved" else hypothesis_of(verdict, sub_cause)
