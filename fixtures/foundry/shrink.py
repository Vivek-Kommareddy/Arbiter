"""Make a failing scenario as small as it gets, so that what is left is the reason it fails."""
from __future__ import annotations

from dataclasses import fields, replace

from fixtures.foundry import harness, render
from fixtures.foundry.spec import Scenario

ORDER = ("company", "scale", "outage", "delay", "raters", "decoy", "change", "remark", "question", "wording", "number", "cited", "clock", "told", "dates", "sql", "repeat", "access", "checker",
         "page", "definitions", "conversation", "context", "segment", "window", "metric")       # what explains least goes first


def outcome(s: Scenario, reruns: bool, rules: str) -> str | None:
    """How it ends, or None when it is not a scenario any more."""
    try:
        return harness.run(s, reruns, rules).outcome
    except (harness.NotPlanted, render.NotWritable):
        return None


def smaller(s: Scenario):
    """Every scenario one step simpler, the biggest steps first."""
    plain = Scenario()
    if len(s.faults) > 1:
        for f in s.faults:
            yield s.without(f.kind)
    for name in ORDER:
        if getattr(s, name) != getattr(plain, name):
            step = {name: getattr(plain, name)} | ({"outage_at": 0} if name == "outage" else {}) | ({"fiscal": 1} if name == "window" else {})
            yield replace(s, **step)
            if name == "outage" and s.outage_at > 1:
                yield replace(s, outage_at=1)


def shrink(s: Scenario, reruns: bool = False, rules: str = "current", same=None) -> Scenario:
    """The simplest scenario reached that still ends the same way. `same(scenario)` may say what counts as the same failure."""
    want = None if same else outcome(s, reruns, rules)
    same = same or (lambda x: outcome(x, reruns, rules) == want)
    moved = True
    while moved:
        moved = False
        for t in smaller(s):
            if same(t):
                s, moved = t, True
                break
    return s


def size(s: Scenario) -> int:
    """How many choices differ from the plain scenario."""
    plain = Scenario()
    return len(s.faults) + sum(getattr(s, f.name) != getattr(plain, f.name) for f in fields(s) if f.name != "faults")


def explain(s: Scenario, reruns: bool = False, rules: str = "current", small: bool = False) -> dict:
    if small:
        s = shrink(s, reruns, rules)
    r = harness.run(s, reruns, rules)
    return {"scenario": s.to_json(), "reruns": reruns, "rules": rules, "outcome": r.outcome, "correct": r.correct, "said": r.said.primary, "also": [c for c, _ in r.said.contributing], "asked_a_person": r.said.reviewed,
            "why_asked": list(r.reasons), "rule": r.rule, "true_causes": sorted(r.truth.causes), "may_say": sorted(r.truth.allowed), "needs_a_person_because": r.truth.why_review, "claims": list(r.claims), **r.detail}
