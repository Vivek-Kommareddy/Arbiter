"""Every family of planted faults against today's Arbiter, and the list of families that do not meet the bar yet.

`known_failures.yaml` is measured, dated and written by `python -m fixtures.foundry.run --write-known`. A family on it is
reported as NOT MET at the end of every run and shown as an expected failure. It fails the suite when it gets worse, and
when it passes and is still listed. A family that is not on it may not let a single wrong verdict through unreviewed.

How many genuinely different inputs: 10 of each family in the normal suite, 600 with ARBITER_DEEP=1; every one has its own
signature (company names and amounts never count).
"""
import os
from math import exp, lgamma, log

import pytest
import yaml

from fixtures.foundry import bounds, families, relations, run

KNOWN = yaml.safe_load(run.KNOWN.read_text())
LISTED = {(f["family"], f["reruns"], f["rules"]): f for f in KNOWN["failures"]}
LISTED_RELATIONS = {(r["relation"], r["reruns"], r["rules"]): r for r in KNOWN["relations"]}
DEEP = os.environ.get("ARBITER_DEEP") == "1"
RULES = ("current", "v2") if DEEP else ("current",)
MODES = [(reruns, rules) for rules in RULES for reruns in (False, True)]
EACH, PAIRS, JOBS = (600, 200, 4) if DEEP else (10, 6, 1)
UNLIKELY = 0.0005


def at_least(k, n, p):
    """The chance of `k` or more of `n` when the true rate is `p`."""
    if k <= 0:
        return 1.0
    if p <= 0:
        return 0.0
    if p >= 1:
        return 1.0
    return sum(exp(lgamma(n + 1) - lgamma(i + 1) - lgamma(n - i + 1) + i * log(p) + (n - i) * log(1 - p)) for i in range(k, n + 1))


def hold_to(name, k, n, known, allowed, not_met, criterion):
    """Judge `k` failures of `n` against the bar, or against the rate measured when it was listed."""
    if known is None:
        assert k <= allowed, f"{name}: {k} of {n} failed, and it is not listed as a known failure (criterion {criterion})"
        return
    rate = known["rate"]
    assert at_least(k, n, known["at_most"]) > UNLIKELY, f"{name} got worse: {k} of {n} failed, against {rate:.1%} when it was measured on {KNOWN['measured']}"
    assert k or (1 - rate) ** n > UNLIKELY, f"{name} looks fixed: 0 of {n}, against {rate:.1%} on {KNOWN['measured']}. Measure again: python -m fixtures.foundry.run --scenarios 21000 --rules both --relations 200 --write-known"
    line = f"criterion {criterion:7} {name:58} {rate:6.1%} on {KNOWN['measured']} ({known.get('escapes', known.get('broken'))} of {known.get('of', known.get('pairs'))}); this run {k} of {n}"
    not_met(line)
    pytest.xfail("not met: " + line)


@pytest.fixture(scope="session")
def measured():
    rows, _ = run.measure(list(families.FAMILIES), EACH, JOBS, seed=1, modes=MODES)
    return {(f["family"], f["reruns"], f["rules"]): f for f in run.by_family(rows)}


@pytest.mark.parametrize("name, reruns, rules", [(n, *m) for n in families.FAMILIES for m in MODES])
def test_no_wrong_verdict_leaves_unseen(name, reruns, rules, measured, not_met):
    f = measured[(name, reruns, rules)]
    assert f["distinct"] == EACH
    known = LISTED.get((name, reruns, rules))
    assert not f["stuck"] or known and known["stuck"], "a case ended with no verdict and nobody waiting for it"
    hold_to(f"{name}, reruns {'on' if reruns else 'off'}, {rules} rules", f["escapes"], f["distinct"], known, run.MOST if DEEP else 0, not_met, f["criterion"])


@pytest.mark.parametrize("name, reruns, rules", [(n, *m) for n in relations.RELATIONS for m in MODES])
def test_what_does_not_matter_does_not_change_the_verdict(name, reruns, rules, not_met):
    if DEEP:
        line = next(r for r in _relations() if (r["relation"], r["reruns"], r["rules"]) == (name, reruns, rules))
        n, k = line["pairs"], line["broken"]
    else:
        n, found = relations.broken(name, PAIRS, seed=1, reruns=reruns, rules=rules)
        k = len(found)
    assert n == PAIRS
    hold_to(f"{name}, reruns {'on' if reruns else 'off'}, {rules} rules", k, n, LISTED_RELATIONS.get((name, reruns, rules)), 0, not_met, relations.RELATIONS[name].criterion)


_deep_relations = []


def _relations():
    if not _deep_relations:
        _deep_relations.extend(run.measure_relations(PAIRS, JOBS, 1, MODES))
    return _deep_relations


def test_the_list_of_known_failures_is_measured_not_written():
    assert KNOWN["measured"] and KNOWN["commit"] and KNOWN["distinct_inputs"] >= run.NEEDED * len(families.FAMILIES)
    for f in KNOWN["failures"]:
        assert f["family"] in families.FAMILIES and f["criterion"] == families.FAMILIES[f["family"]].criterion
        assert f["of"] >= run.NEEDED and f["rate"] == round(f["escapes"] / f["of"], 4) and f["at_most"] == round(bounds.upper(f["escapes"], f["of"]), 4)
    for r in KNOWN["relations"]:
        assert r["relation"] in relations.RELATIONS and r["broken"] > 0


def test_a_listed_family_cannot_get_worse_or_be_fixed_unnoticed():
    known, said = {"rate": 0.4, "at_most": 0.43, "escapes": 240, "of": 600}, []
    with pytest.raises(pytest.xfail.Exception):
        hold_to("x", 4, 10, known, 0, said.append, "1")
    assert said and "40.0%" in said[0]
    with pytest.raises(AssertionError, match="got worse"):
        hold_to("x", 11, 11, known, 0, said.append, "1")
    with pytest.raises(AssertionError, match="looks fixed"):
        hold_to("x", 0, 30, known, 0, said.append, "1")
    with pytest.raises(AssertionError, match="not listed"):
        hold_to("x", 1, 10, None, 0, said.append, "1")
