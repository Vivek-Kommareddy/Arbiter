"""What the case page says an agent found. A sentence may say no more than the row it is made from: not what the row leaves out, and not
the opposite of what the trial showed."""
import itertools
import re

import pytest

from board.findings import CLAIMS
from board.schema import SUB_CAUSES
from core import dossier

TRIALS = CLAIMS["experiment"]["name"].split(":")[1].split("|")
SUBJECT = {"source_health": "main.a.daily", "clause_repair": "measure", "baseline": "test-identity", "status": "main.a.daily"}
# Words of a program, not of a person. A name of a table keeps its underscores.
CODES = re.compile(r"\((?:s|es)\)|\bNone\b|\bHypothesis \d|\btier\b|\bsub.cause|\bnot applicable\b|" + "|".join(c.replace("_", " ") for c in SUB_CAUSES if c not in ("tool_error", "wrong_agent")) + r"|\btool error\b|\b(?:ai|data|belief) wrong\b")


def _said(name, outcome, **more):
    return dossier.trial({"name": name, "outcome": outcome, "points_to": more.pop("points_to", "missing_knowledge"), "subject": more.pop("subject", SUBJECT.get(name, "net_revenue")), **more})


def test_a_definition_that_was_found_is_never_said_to_be_missing():
    """The trial asks whether the definition is missing, so "refuted" means that there is one."""
    assert _said("ontology_lookup", "supports") == "The ontology holds no definition of net revenue."
    assert _said("ontology_lookup", "refutes").startswith("The ontology holds a definition of net revenue")


def test_a_figure_nobody_has_explains_nothing():
    n = 0
    for name, outcome, value, beside in itertools.product(TRIALS, ("supports", "refutes", "inconclusive"), (None, 16_200_000.0), (None, 16_405_000.0)):
        for points in ("missing_knowledge", "wrong_metric_definition", ""):
            said = _said(name, outcome, value=value, compared_with=beside, points_to=points)
            assert "explains the gap" not in said and "not on record" not in said and "None" not in said, (name, outcome, value, beside, said)
            n += 1
    print(f"\n{n} trials")


def test_what_could_not_be_told_is_not_said_either_way():
    """The third outcome is neither of the other two, for every trial that has all three."""
    for name in ("source_health", "baseline", "access_removed", "sql_forensics", "clause_repair", "rate_comparison"):
        said = {o: _said(name, o, runs=6, passed=2, value=3.0, compared_with=0.5) for o in ("supports", "refutes", "inconclusive")}
        assert len(set(said.values())) == 3, said
    assert "was sound" not in _said("source_health", "inconclusive") and "not known" in _said("source_health", "inconclusive")
    assert "does not repeat" not in _said("baseline", "inconclusive", runs=6, passed=2)
    assert "follows the certified route" not in _said("sql_forensics", "inconclusive")


def test_runs_with_and_without_are_not_added_up_into_one_rate():
    """The row holds the runs of both sides and the right answers of one: six right of six without it is not "6 of 12"."""
    said = _said("rate_comparison", "supports", runs=12, passed=6, value=0.001, compared_with=0.0, subject="main.a.raw")
    assert "6 of 12" not in said and "6 right answers" in said and "main.a.raw" in said


def test_no_sentence_on_a_case_page_holds_a_code():
    full = {"num": 2.0, "int": 2, "bool": True, "ids": ["a"], "id": "net_revenue", "name": "a.b", "token": "net_revenue", "date": "2026-12-01", "names": ["a.b"]}
    n = 0
    for claim, fields in CLAIMS.items():
        options = {k: t.split(":")[1].split("|") if str(t).startswith("enum:") else [full.get(t, "a.b")] for k, t in fields.items()}
        first = {k: v[0] for k, v in options.items()}
        for value in [first, *({**first, k: x} for k, v in options.items() for x in v), *({**first, k: x} for k, t in fields.items() if t == "int" for x in (0, 1))]:
            if claim == "deep_dive":
                value = {**value, "hypothesis": "ai_wrong:wrong_source"}
            said = dossier.describe({"claim": claim, "value": value, "agent": "diagnoser"})
            assert not CODES.search(said), (claim, value, said)
            assert not re.search(r"\b1 (?:experiments|questions|runs|ratings|rounds|changes)\b", said), said
            n += 1
    print(f"\n{n} sentences of {len(CLAIMS)} claims")


@pytest.mark.parametrize("agent", ["diagnoser", "hunter", "context_keeper", "sceptic", "access_steward", "reconciler", "analyst", "lineage", "forensic", "repairer"])
def test_an_agent_with_nothing_to_do_says_what_it_looked_at(agent):
    said = dossier.describe({"claim": "skipped", "value": {"reason": "not_applicable"}, "agent": agent})
    assert "Nothing to check" not in said and len(said) > 30 and said.endswith(".")


def test_the_page_of_every_played_case_agrees_with_itself(stage3):
    """The label of a trial, its outcome and its sentence stand side by side, for every case of the invented set."""
    s, n = stage3.store, 0
    for case in s.select("cases"):
        found, said = s.select("findings", {"case_id": case["case_id"]}, order="created_at asc"), s.select("verdicts", {"case_id": case["case_id"]}, order="created_at asc")
        page = dossier.build(s, stage3.cfg, case, found, said)
        sick = {f["value"]["asset"] for f in found if f["claim"] == "source_unhealthy"}
        for x in page["experiments"]:
            assert not CODES.search(x["sentence"] + x["asks"]), x
            if x["name"] == "ontology_lookup":
                assert ("holds no definition" in x["sentence"]) == (x["outcome"] == "supports")
            assert not [a for a in sick if f"{a} was sound" in x["sentence"]]
            n += 1
        for g in page["gaps"]:
            assert not CODES.search(g), g
        for c in page["causes"]:
            assert not CODES.search(c["sentence"]) and "awaiting approval" not in c["sentence"], c
    print(f"\n{n} trials")
