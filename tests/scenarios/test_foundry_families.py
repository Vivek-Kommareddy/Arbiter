"""Every family of planted faults against today's Arbiter, and the list of families that do not meet the bar yet.

`known_failures.yaml` is measured, dated and written by `python -m fixtures.foundry.run --write-known`. A family on it is
reported as NOT MET at the end of every run and shown as an expected failure. A family that is not on it may not let a single
wrong verdict through unreviewed.

The normal suite runs the same inputs every time, and the file says how each one ended. One that ended well and does not any
more fails the suite, whatever the others do, so a family that already fails half the time cannot get worse unseen. When none
of the known failures shows any more, the family looks fixed and has to be measured again.

How many genuinely different inputs: 20 of each family in the normal suite, 600 with ARBITER_DEEP=1; every one has its own
signature (company names and amounts never count). The deep ones are other inputs than those the rates were measured on, so
there a family is worse when the difference is more than luck allows.
"""
import functools
import os

import pytest
import yaml

from fixtures.foundry import bounds, families, relations, run

KNOWN = yaml.safe_load(run.KNOWN.read_text())
LISTED = {(f["family"], f["reruns"], f["rules"]): f for f in KNOWN["failures"]}
LISTED_RELATIONS = {(r["relation"], r["reruns"], r["rules"]): r for r in KNOWN["relations"]}
DEEP = os.environ.get("ARBITER_DEEP") == "1"
RULES = ("current", "v2") if DEEP else ("current",)
MODES = [(reruns, rules) for rules in RULES for reruns in (False, True)]
THEN = KNOWN["suite"]
EACH_IN_SUITE = run.SUITE["each"]
EACH, PAIRS, SEED, JOBS = (600, 200, 1, 4) if DEEP else (THEN["each"], THEN["pairs"], THEN["seed"], 1)


def hold_to(name, k, n, known, allowed, not_met, criterion, then=None, now=None):
    """Judge `k` failures of `n` against the bar, or against what was measured when it was listed. `then` and `now` are the
    places of the failures among the same inputs, at the time of the list and today."""
    if then is not None:
        fresh = sorted(set(now) - set(then))
        assert not fresh, f"{name} got worse: {len(fresh)} of {n} inputs that ended well on {KNOWN['measured']} do not any more (inputs {fresh}; criterion {criterion})"
        if then and not now:
            run.looks_fixed(f"{name} looks fixed: none of the {len(then)} inputs that failed on {KNOWN['measured']} fails now")
    if known is None:
        assert k <= max(allowed, len(then or ())), f"{name}: {k} of {n} failed, and it is not listed as a known failure (criterion {criterion})"
        return
    rate = known["rate"]
    if then is None:
        assert not run.clearly_worse(k, n, known), f"{name} got worse: {k} of {n} failed, against {rate:.1%} when it was measured on {KNOWN['measured']}"
        if not k and (1 - rate) ** n <= run.UNLIKELY:
            run.looks_fixed(f"{name} looks fixed: 0 of {n}, against {rate:.1%} on {KNOWN['measured']}")
    line = f"criterion {criterion:7} {name:58} {rate:6.1%} on {KNOWN['measured']} ({known.get('escapes', known.get('broken'))} of {known.get('of', known.get('pairs'))}); this run {k} of {n}"
    not_met(line)
    pytest.xfail("not met: " + line)


@functools.cache
def measured(name):
    """One family in all its modes, so that families can be run apart from each other and side by side."""
    rows, _ = run.measure([name], EACH, JOBS, seed=SEED, modes=MODES)
    return {(f["family"], f["reruns"], f["rules"]): f for f in run.by_family(rows)}, None if DEEP else run._ended(rows)


@pytest.mark.parametrize("name, reruns, rules", run.lines_of(list(families.FAMILIES), MODES))
def test_no_wrong_verdict_leaves_unseen(name, reruns, rules, not_met):
    lines, ended = measured(name)
    f, letters = lines[(name, reruns, rules)], {}
    assert f["distinct"] == EACH and not f["idle"]
    if not DEEP:
        listed, mode = THEN["families"].get(name), "on" if reruns else "off"
        assert listed and listed["inputs"] == ended[name]["inputs"], f"{name}: these are not the inputs that were measured. Measure again: python -m fixtures.foundry.run --write-known"
        letters = {k: [i for i, c in enumerate(x[mode]) if c.isupper()] for k, x in (("then", listed), ("now", ended[name]))}
    known = LISTED.get((name, reruns, rules))
    assert not f["stuck"] or known and known["stuck"], "a case ended with no verdict and nobody waiting for it"
    hold_to(f"{name}, reruns {'on' if reruns else 'off'}, {rules} rules", f["escapes"], f["distinct"], known, run.MOST if DEEP else 0, not_met, f["criterion"], **letters)


@pytest.mark.parametrize("name, reruns, rules", [(n, *m) for n in relations.RELATIONS for m in MODES])
def test_what_does_not_matter_does_not_change_the_verdict(name, reruns, rules, not_met):
    if DEEP:
        line = next(r for r in _relations() if (r["relation"], r["reruns"], r["rules"]) == (name, reruns, rules))
        n, k, places = line["pairs"], line["broken"], {}
    else:
        now, then = run.suite_relation(name, reruns), THEN["relations"][name]["on" if reruns else "off"]
        assert now["inputs"] == then["inputs"], f"{name}: these are not the pairs that were measured. Measure again: python -m fixtures.foundry.run --write-known"
        n, k, places = now["pairs"], len(now["broken"]), {"then": then["broken"], "now": now["broken"]}
    assert n == PAIRS
    hold_to(f"{name}, reruns {'on' if reruns else 'off'}, {rules} rules", k, n, LISTED_RELATIONS.get((name, reruns, rules)), 0, not_met, relations.RELATIONS[name].criterion, **places)


_deep_relations = []


def _relations():
    if not _deep_relations:
        _deep_relations.extend(run.measure_relations(PAIRS, JOBS, SEED, MODES))
    return _deep_relations


def test_the_list_of_known_failures_is_measured_not_written():
    assert KNOWN["measured"] and KNOWN["commit"] and KNOWN["distinct_inputs"] >= run.NEEDED * len(families.FAMILIES)
    for f in KNOWN["failures"]:
        assert f["family"] in families.FAMILIES and f["criterion"] == families.FAMILIES[f["family"]].criterion
        assert f["of"] >= run.NEEDED and f["rate"] == round(f["escapes"] / f["of"], 4) and f["at_most"] == round(bounds.upper(f["escapes"], f["of"]), 4)
    for r in KNOWN["relations"]:
        assert r["relation"] in relations.RELATIONS and r["broken"] > 0
    assert {k: THEN[k] for k in run.SUITE} == run.SUITE and set(THEN["families"]) == set(families.FAMILIES) and set(THEN["relations"]) == set(relations.RELATIONS)
    for name, line in THEN["families"].items():
        assert [len(line[m]) for m in ("off", "on")] == [EACH_IN_SUITE if r in families.FAMILIES[name].reruns else 0 for r in (False, True)] and set(line["off"] + line["on"]) <= set(run.LETTER.values())


def test_a_listed_family_cannot_get_worse_or_be_fixed_unnoticed(monkeypatch):
    known, said = {"rate": 0.4, "at_most": 0.43, "escapes": 240, "of": 600}, []
    ends = lambda k, n, then=None, now=None, known=known: hold_to("x", k, n, known, 0, said.append, "1", then, now)  # noqa: E731
    with pytest.raises(pytest.xfail.Exception):
        ends(2, 10, [3, 4, 5], [4, 5])
    assert said and "40.0%" in said[0]
    with pytest.raises(AssertionError, match="got worse"):
        ends(3, 10, [3, 4, 5], [4, 5, 6])                                   # no more than before, and another one
    with pytest.raises(AssertionError, match="looks fixed"):
        ends(0, 10, [3], [])
    with pytest.raises(AssertionError, match="not listed"):
        ends(1, 10, known=None)
    with pytest.raises(AssertionError, match="got worse"):                  # the deep run has other inputs
        ends(480, 600)
    with pytest.raises(pytest.xfail.Exception):
        ends(250, 600)
    with pytest.raises(AssertionError, match="looks fixed"):
        ends(0, 600)
    monkeypatch.setattr(run, "PLANTED", True)                               # a planted fault may hide a known one: that is no news
    with pytest.raises(pytest.xfail.Exception):
        ends(0, 10, [3], [])


def test_no_listed_family_can_fail_everywhere_and_stay_green():
    """Every family that had an input ending well has one that can be lost, and the letters say which."""
    for name, line in THEN["families"].items():
        for mode in ("off", "on"):
            fine = [i for i, c in enumerate(line[mode]) if c.islower()]
            if fine:
                with pytest.raises(AssertionError, match="got worse"):
                    hold_to(name, EACH_IN_SUITE, EACH_IN_SUITE, {"rate": 1.0, "at_most": 1.0}, 0, [].append, "1", [i for i in range(EACH_IN_SUITE) if i not in fine], list(range(EACH_IN_SUITE)))
    assert [n for n, line in THEN["families"].items() if not any(c.islower() for c in line["off"] + line["on"])] in ([], ["two_definitions"])
