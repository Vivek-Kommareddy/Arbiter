"""The regression library. `regressions.yaml` holds every defect the foundry found, made small. `held.json` holds scenarios Arbiter answered rightly when it was written, which must stay right.

One scenario for each distinct way the board could look, and up to twelve plain ones for each true cause. What is right is
said by the oracle. A person may be asked more often than before, for at most one in ten of the plain ones (criterion 2);
a wrong or incomplete verdict that nobody is asked about is a regression, however many others are fixed.
"""
import collections
import json

import pytest
import yaml

from fixtures.foundry import harness, oracle, run
from fixtures.foundry.spec import Scenario

DEFECTS = yaml.safe_load(run.DEFECTS.read_text())
HELD = json.loads(run.HELD.read_text())["held"]


@pytest.fixture(scope="module")
def ended():
    return [(h, harness.run(Scenario.from_json(h["scenario"]), h["reruns"])) for h in HELD]


def test_what_was_right_is_never_wrong_again(ended):
    lost = [(r.outcome, r.said.primary, [c for c, _ in r.said.contributing], json.dumps(h["scenario"]), h["reruns"]) for h, r in ended if r.outcome in oracle.ESCAPES + ("stuck",)]
    assert not lost, f"{len(lost)} of {len(HELD)} scenarios that were right are not any more: {lost[:3]}"


def test_no_more_than_one_in_ten_plain_cases_is_newly_sent_to_a_person(ended):
    groups = collections.defaultdict(list)
    for h, r in ended:
        if h["plain"]:
            groups[h["group"], h["reruns"]].append(r.outcome == "right")
    assert len(groups) >= 16
    worse = {k: f"{len(v) - sum(v)} of {len(v)}" for k, v in groups.items() if len(v) - sum(v) > max(1, len(v) / 10)}
    assert not worse, f"these plain cases were settled and now wait for a person: {worse}"


def test_the_library_is_varied_and_every_entry_is_its_own_input():
    signatures = {(Scenario.from_json(h["scenario"]).signature(), h["reruns"]) for h in HELD}
    assert len(signatures) == len(HELD) >= 200


@pytest.mark.parametrize("d", DEFECTS["defects"], ids=lambda d: d["name"])
def test_a_defect_that_was_found_is_open_or_gone_for_good(d, not_met):
    ends = [harness.run(Scenario.from_json(json.dumps(d["scenario"])), reruns) for reruns in (False, True)]
    bad = [f"{r.said.primary} ({r.outcome})" for r in ends if r.outcome in oracle.ESCAPES + ("stuck",)]
    if not d["open"]:
        assert not bad, f"this was fixed and has come back: {d['about']}: {bad}"
        return
    if not bad:
        run.looks_fixed(f"fixed: {d['about']}. Close it for good: python -m fixtures.foundry.run --close-fixed")
    line = f"defect      {d['name']:38} {d['about']}"
    not_met(line)
    pytest.xfail("not met: " + line)


def test_a_fixed_defect_is_closed_and_one_that_returns_is_reported(tmp_path, monkeypatch):
    path = tmp_path / "regressions.yaml"
    entry = lambda name, is_open, s: f"- name: {name}\n  about: {json.dumps('what it was')}\n  open: {is_open}\n  scenario: {json.dumps(s)}\n"  # noqa: E731
    path.write_text("measured: '2026-01-01'\ndefects:\n" + entry("still", "true", {"company": 2}) + entry("gone", "true", {}) + entry("back", "false", {"company": 2}))
    monkeypatch.setattr(harness, "run", lambda s, reruns: type("R", (), {"outcome": "wrong" if s.company == 2 else "right"}))
    assert run.close_fixed(path) == (["gone"], ["back"])
    assert [d["open"] for d in yaml.safe_load(path.read_text())["defects"]] == [True, False, False]
