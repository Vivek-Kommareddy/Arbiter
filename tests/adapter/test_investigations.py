"""Whole investigations through the real adapter against the invented workspace, with one part of it failing at some moment.

The verdict must be the one a clean run gives, or the case must be put off with nothing decided; and once the workspace is
back, the case that was put off must reach the clean verdict. An outage that shifts a verdict is the fault looked for."""
import json
import random
import shutil
from datetime import timedelta

import pytest

from agents.base import Ctx
from agents.friday import agent as friday_agent
from core import approvals, fixes, pipeline, util
from core.config import Config
from core.databricks_platform import DatabricksPlatform
from core.log import set_setting
from core.platform import Unavailable
from fixtures import world as W
from fixtures.sim import SimPlatform
from tests.adapter import calendar_reference
from tests.adapter.conftest import DEEP, FAST
from tests.adapter.fake_workspace import OUTAGES, Lakehouse, commit

SCENARIOS = ("D1", "D2", "D3", "D4", "D5", "D6", "B1", "O1", "S1")
FLAGS = {"reruns": True, "genie_one_mcp": True, "genie_code_task": True, "ontology_mcp": True, "hosted_models": True}


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    """The invented company after intake, in a file, and one case per labelled scenario."""
    from conftest import World
    path = tmp_path_factory.mktemp("world") / "world.db"
    w = World(path=str(path))
    cases = {}
    for label, e in [(e["scenario"], (t, e)) for t, e in w.data["expected"].items()]:
        case = next((c for c in w.store.select("cases") if c["turn_id"] == e[0]), None)
        if case and label not in ("noise", "background"):
            cases.setdefault(label, (case["case_id"], e[1]["verdict"], e[1]["sub_cause"]))
    now = util.now()
    w.store._run("PRAGMA wal_checkpoint(TRUNCATE)", [])
    return path, cases, now


@pytest.fixture()
def company(workspace, seeded, tmp_path):
    """`company()` gives a fresh copy of the store and an adapter whose workspace knows the invented company."""
    path, cases, now = seeded
    sim = SimPlatform(Config.load(), None)
    sim._takes = lambda *a: None

    def genie(question, who):
        a = W.genie_answer(question)
        if a["status"] == "error":
            return {"isError": True, "content": [{"type": "text", "text": a["error"]}]}
        return {"content": [{"type": "text", "text": a["text"]}], "structuredContent": {"cited_assets": a["cited"], "agent": a["agent"]}}

    def checker(p):
        v, w = W.certified_value(p["question"]), calendar_reference.window(W.parse(p["question"])["window"], p["as_of"] or None)
        if p.get("probe"):
            return "PROBE: INCONCLUSIVE"
        return json.dumps({"value": v, "period_start": w.start.isoformat(), "period_end": w.end.isoformat(), "segment": W.parse(p["question"])["segment"]})

    def model(prompt):
        if "\n\nQUESTION (data" not in prompt:
            sim.store = object()
            return sim.complete(prompt)
        c = sim.describe(json.loads(prompt.split("\n")[-1]))
        return json.dumps({"metric": c.metric, "ambiguous": c.ambiguous, "variants": [{"kind": v.kind, "question": v.question} for v in c.variants]})

    def ontology(query):
        c = sim.describe(query)
        return {"structuredContent": {"owner": c.owner, "domain": c.domain, "pages": [{"id": 1}] if c.has_definition_page else [] if c.has_definition_page is False else None,
                                      "certified_definitions": [{"id": f"d{i}"} for i in range(c.certified_definitions)]}}
    import fixtures.sim as S
    real, S.setting = S.setting, lambda store, key, default=None: default
    workspace.genie, workspace.checker, workspace.model, workspace.ontology = genie, checker, model, ontology
    n = [0]

    def make():
        n[0] += 1
        copy = tmp_path / f"run{n[0]}.db"
        shutil.copy(path, copy)
        lake = Lakehouse(str(copy))
        for name, a in W.ASSETS.items():
            if a["type"] == "table":
                at = lambda h: util.iso(now - timedelta(hours=h))[:19].replace("T", " ")  # noqa: E731
                old = [commit(0, at(900), "WRITE"), commit(1, at(a["age_h"] + (0 if a["age_h"] > 60 else 72)), "WRITE")]
                late = [commit(2, at(W.CHANGED_HOURS_AGO), "DROP COLUMNS", None)] if name == W.CHANGED_ASSET else []
                lake.commits[name] = old + late + [commit(3 + i, at(h), "WRITE") for i, h in enumerate((a["age_h"] + 48, a["age_h"] + 24, a["age_h"])) if a["age_h"] <= 60]
        set_setting(lake, "features", FLAGS, "test")
        set_setting(lake, "budget", {"rerun_spend_cap_per_day": 5000}, "test")
        cfg = Config.load(overrides=FAST).with_overrides({"features": FLAGS, "thresholds": {"reruns_per_variant": 1}})
        return lake, cfg, DatabricksPlatform(cfg, lake)
    yield make, cases
    S.setting = real


def ruling(store, case_id):
    v = approvals.current_verdict(store, case_id)
    return v and (v["verdict"], v["sub_cause"], v["rule"])


def test_an_outage_puts_a_case_off_or_changes_nothing(company, workspace):
    """Default: 30 runs, each scenario with three or four kinds of outage; the part that fails, the moment, and whether it lasts
    rotate. ARBITER_DEEP=1: every scenario, kind, part, passing and lasting (726). A part a scenario never calls is left out."""
    make, cases = company
    rng, clean, out, odd = random.Random(3), {}, {"clean": 0, "postponed": 0}, []
    parts = ("genie", "jobs", "models", "ontology")
    present = [s for s in SCENARIOS if s in cases]
    assert len(present) >= 7
    for s in present:
        store, cfg, p = make()
        workspace.reset()
        pipeline.advance(store, cfg, p, cases[s][0])
        clean[s] = ruling(store, cases[s][0]), {part: len(workspace.calls(part)) for part in parts}
        assert clean[s][0], f"{s}: a clean run must reach a verdict"
    plans = [(s, kind, part, lasting) for s in present for kind in OUTAGES for part in parts for lasting in (False, True)] if DEEP else \
            [(s, kind, parts[(i + j) % 4], (i + j // 3) % 2 == 0) for i, s in enumerate(present) for j, kind in enumerate(OUTAGES) if (i + j) % 3 == 0]
    for s, kind, part, lasting in plans:
        (want, calls), case_id = clean[s], cases[s][0]
        if not calls[part]:
            continue
        store, cfg, p = make()
        workspace.reset()
        workspace.fail(part, kind, rng.randrange(calls[part]), 10 ** 6 if lasting else 1)
        try:
            pipeline.advance(store, cfg, p, case_id)
            got = "clean"
        except Unavailable:
            got = "postponed"
            workspace.reset()
            pipeline.advance(store, cfg, DatabricksPlatform(cfg, store), case_id)       # the workspace is back, and another worker has it
        out[got] += 1
        if ruling(store, case_id) != want:
            odd.append((s, kind, part, lasting, got, ruling(store, case_id), want))
        if any(h["strikes"] for h in friday_agent.healths(store).values()):
            odd.append((s, kind, part, "an agent was blamed for an outage"))
    assert not odd, (len(odd), odd[:5])
    assert out["clean"] >= len(plans) // 8 and out["postponed"] >= len(plans) // 8, out
    assert sum(out.values()) == (726 if DEEP else 30)
    print(out, {s: c[0] for s, c in clean.items()})


def test_a_pipeline_that_loads_under_an_unlisted_name_puts_no_blame_on_the_data(company):
    """Every load but the first is a commit whose name nobody listed. The tables are fine: "the data was wrong" would be a guess."""
    make, cases = company
    for s in ("B1", "O1"):
        store, cfg, p = make()
        for c in (c for commits in store.commits.values() for c in commits if c["operation"] == "WRITE" and c["version"] > 0):
            c["operation"] = "DLT REFRESH"
        pipeline.advance(store, cfg, p, cases[s][0])
        assert ruling(store, cases[s][0])[0] in (cases[s][1], "unresolved"), s
        assert store.count("findings", {"case_id": cases[s][0], "claim": "source_unhealthy"}) == 0


def test_a_missing_table_with_an_unlucky_name_does_not_hold_its_case_for_ever(company):
    make, cases = company
    found = []
    for name in ("visits", "sessions", "maintenance"):
        store, cfg, p = make()
        store.update("turns", {"turn_id": store.get("cases", cases["D2"][0])["turn_id"]}, {"cited_assets": [f"main.web.{name}"]})
        store.errors = {f"`{name}`": RuntimeError(f"[TABLE_OR_VIEW_NOT_FOUND] The table or view `main`.`web`.`{name}` cannot be found. SQLSTATE: 42P01")}
        pipeline.advance(store, cfg, p, cases["D2"][0])
        found.append(ruling(store, cases["D2"][0]))
    assert found[0] and found == [found[0]] * 3


def test_a_question_genie_one_never_finishes_gets_its_verdict(company):
    """The turn timed out, and its question times out again while others are answered: the case ends with that as the cause."""
    make, _ = company
    store, _, _ = make()
    slow = [t["turn_id"] for t in store.select("turns") if (t["error"] or "").startswith("TIMEOUT")]
    case = next(c["case_id"] for c in store.select("cases", order="case_id asc") if c["turn_id"] in slow)
    store, cfg, p = make()
    pipeline.advance(store, cfg, p, case)
    assert ruling(store, case)[:2] == ("ai_wrong", "tool_error")


def test_an_outage_of_genie_one_proves_no_fix(company, workspace):
    """Genie One is right all along and the draft does nothing. One failed call before it must not make the draft look like a cure."""
    make, cases = company
    right = lambda q, who: {"content": [{"type": "text", "text": f"It was {W.certified_value(q)}"}]}  # noqa: E731
    for text in (None, "The request timed out. Please try again.", "HTTP 503 from upstream", "rate limit exceeded", "Something went wrong."):
        for down in (1, 2) if text else (0,):
            store, cfg, p = make()
            n = [0]

            def genie(q, who):
                n[0] += 1
                return {"isError": True, "content": [{"type": "text", "text": text}]} if n[0] <= down else right(q.split("---\n")[-1], who)
            workspace.genie = genie
            store.insert("fixes", {"fix_id": "fix_x", "case_id": cases["D2"][0], "type": "agent_instruction", "title": "t", "target": "t", "draft": "useless", "state": "drafted", "created_at": util.iso()})
            try:
                got = fixes.prove(Ctx(store, cfg, p, store.get("cases", cases["D2"][0])), store.get("fixes", "fix_x"), {"sub_cause": "wrong_metric_definition"})["status"]
            except Unavailable:
                got = "postponed"
            # Where nothing fails to begin with there is nothing to show: `inconclusive`, which passes no gate either.
            assert got in ("failed", "postponed", "inconclusive") and (text or got == "inconclusive"), (text, down, got)
