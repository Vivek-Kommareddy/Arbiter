"""Every investigator asks about the day of the question, never about today: a figure, a route or a table's health read as of now may have
changed since, and would accuse an answer that was right when it was given."""
import inspect

import pytest

from agents.access_steward.agent import AccessSteward
from agents.analyst.agent import Analyst
from agents.diagnoser.agent import Diagnoser
from agents.forensic.agent import Forensic
from agents.lineage.agent import Lineage
from agents.reconciler.agent import Reconciler
from agents.repairer.agent import Repairer
from agents.verifier.agent import Verifier
from core import util
from tests.investigators.test_b2_figures import AT, RIGHT, STATEMENTS, Company, rows, scene, spec, total, wrong

WHEN = ("at", "until", "version_at")


class Recorded(Company):
    """A company that writes down which day it was asked about."""
    def __getattribute__(self, name):
        got = super().__getattribute__(name)
        if name.startswith("_") or not inspect.ismethod(got) or not (when := [p for p in inspect.signature(got).parameters if p in WHEN]):
            return got

        def call(*a, **kw):
            self.days.append((name, inspect.signature(got).bind(*a, **kw).arguments.get(when[0])))
            return got(*a, **kw)
        return call


@pytest.mark.parametrize("statement", ["as certified", "the month before", "no period", None])
def test_about_the_day_of_the_question(store, cfg, monkeypatch, statement):
    monkeypatch.setattr("tests.investigators.test_b2_figures.Company", Recorded)
    monkeypatch.setattr(Recorded, "days", [], raising=False)
    sql, change = STATEMENTS[statement or "the month before"]
    told = total(rows(), spec(**change))
    seen = {}
    for agent in (AccessSteward, Analyst, Diagnoser, Forensic, Lineage, Reconciler, Repairer, Verifier):
        for t, k in (("turns", "turn_id"), ("cases", "case_id"), ("findings", "case_id")):
            store.delete(t, {k: "t1" if t == "turns" else "case1"})
        Recorded.days = []
        ctx = scene(store, cfg, sql, told, [] if agent in (Verifier, AccessSteward) else [wrong(told, RIGHT)], checker=lambda q: RIGHT, turn={} if statement else {"sql": None})
        agent().run(ctx)
        seen[agent.__name__] = set(Recorded.days)
    days = {(n, d) for s in seen.values() for n, d in s}
    assert {n for n, _ in days} >= {"verify", "asset_health"} and {d for _, d in days} == {util.iso(AT)}
    assert any(n == "verify" for n, _ in seen["Diagnoser"]) is (statement is None), "without a statement it compares with the figures of the questions nearby"
