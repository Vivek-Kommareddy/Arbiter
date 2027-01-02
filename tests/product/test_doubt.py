"""The certified figure is in doubt: two checks gave two figures, or the certified table was wrong itself. What follows from that outside
the texts people are sent: the register of recalls, the page of a case, the proof of a fix, auto mode, and the brief to data governance."""
import itertools

import pytest
from fastapi.testclient import TestClient

from agents.base import Ctx
from agents.steward import agent as steward
from app.backend import main
from core import approvals, fixes, truth, util
from core.log import set_setting

MOVED = ("source_unhealthy", {"asset": "main.a.b", "check": "changed_just_before", "material": "unknown", "figure_before": 90.0, "figure_after": 100.0})      # a fault or a correction
CONFLICT = ("check_conflict", {"between": "second_route", "gap": 0.3})
SICK = ("source_unhealthy", {"asset": "main.a.b", "check": "partial_load", "material": "yes"})       # and nobody can name the certified table, so it counts as that one
ROLES = ("reviewer", "approver", "governance", "admin")


def _find(s, case_id, claim, value):
    s.insert("findings", {"finding_id": util.new_id("fnd"), "case_id": case_id, "agent": "reconciler", "agent_version": "1", "claim": claim, "value": value, "evidence": [], "confidence": 0.9, "cost": 0.0, "created_at": util.iso()})


def _clear(s, case_id):
    for claim in truth.DOUBTS:
        s.delete("findings", {"case_id": case_id, "claim": claim})


@pytest.fixture()
def recalled(make_world, monkeypatch):
    """A case that took answers back with a corrected figure, and the app on its board."""
    w = make_world(reruns=True, outbound=True, investigate=True)
    for c, _, v in w.labelled():
        if v and v["verdict"] == "ai_wrong":
            w.approve_all(c["case_id"])
            if w.store.count("recalls", {"case_id": c["case_id"], "corrected_value": ("!=", None)}):
                break
    _clear(w.store, c["case_id"])
    monkeypatch.setattr(main, "STORE", w.store)
    return w, c["case_id"]


@pytest.mark.parametrize("doubt", [CONFLICT, SICK], ids=["two checks differ", "the certified table was wrong"])
def test_no_page_states_the_figure_of_a_recall_that_is_in_doubt(recalled, doubt):
    """People on staff see the register and the case. The figure is no more the certified one for them than for whoever got the answer."""
    w, case_id = recalled
    api = TestClient(main.app)

    def seen(role):
        get = lambda path: api.get("/api" + path, headers={"x-arbiter-dev-role": role}).json()  # noqa: E731
        return [r for r in get("/recalls?page_size=200")["recalls"] if r["case_id"] == case_id], get(f"/cases/{case_id}")["recalls"]
    sure = {r["recall_id"]: r["corrected_value"] for r in w.store.select("recalls", {"case_id": case_id})}
    for role in ROLES:
        rows, mine = seen(role)
        assert {r["recall_id"]: r["corrected_value"] for r in rows} == sure == {r["recall_id"]: r["corrected_value"] for r in mine}
        assert all("The certified figure for it is" in r["sentence"] for r in rows) and rows
    _find(w.store, case_id, *doubt)
    for role in ROLES:
        rows, mine = seen(role)
        assert len(rows) == len(mine) == len(sure) and not any(r["corrected_value"] for r in rows + mine), role
        assert all("The certified figure is not shown beside it, because" in r["sentence"] for r in rows)
        said = " ".join(r["sentence"] for r in rows)
        assert not any(truth.num(v, r["wrong_value"]) in said for r in rows for v in (sure[r["recall_id"]],))


def _drafted(w, clean=True):
    """A case with a correction that needs a proof, and that correction as it was drafted."""
    for f in w.store.select("fixes", {"type": "ontology_page"}, order="fix_id asc"):
        if (f["proof"] or {}).get("status") == "passed":
            w.store.update("fixes", {"fix_id": f["fix_id"]}, {"state": "drafted", "proof": None})
            if clean:
                _clear(w.store, f["case_id"])
            return w.store.get("cases", f["case_id"]), w.store.get("fixes", f["fix_id"])
    raise AssertionError("no fix passed its proof")


@pytest.mark.parametrize("doubt, why, text", [(None, None, None), (CONFLICT, "disputed", "Two checks gave different figures"), (SICK, "unsound", "A table the checked figure is worked out from may not have been right"),
                                                (MOVED, "unsound", "A table the checked figure is worked out from may not have been right")],
                         ids=["beyond doubt", "two checks differ", "the certified table was wrong", "a change moved the figure"])
def test_a_proof_against_a_figure_in_doubt_says_so_and_auto_mode_leaves_it_to_a_person(make_world, doubt, why, text):
    """The runs pass or fail against the checked figure. If that is wrong, a wrong answer passes, and no policy may send such a fix by itself."""
    w = make_world(reruns=True, investigate=True)
    s, kind = w.store, "ontology_page"
    w.flags(auto_mode=True)
    set_setting(s, "rollback_tested", {kind: True}, "test")
    approvals.set_mode(s, w.base, kind, "admin@example.invalid", mode="auto", min_confidence=0.5)
    case, fix = _drafted(w)
    if doubt:
        _find(s, case["case_id"], *doubt)
    proof = fixes.prove(Ctx(s, w.cfg, w.platform, case), fix, w.verdict(case["case_id"]))
    assert proof["status"] == "passed" and proof["figure_in_doubt"] == why and (text is None or proof["caution"].startswith(text))
    checks = {c["name"]: c for c in approvals.auto_checks(s, w.cfg, s.get("fixes", fix["fix_id"]))}
    assert checks["proof_passed"]["ok"] is (doubt is None) and ("itself in doubt" in checks["proof_passed"]["detail"]) is bool(doubt)
    assert all(c["ok"] for n, c in checks.items() if n != "proof_passed"), checks
    out = approvals.submit(s, w.cfg, w.platform, fix["fix_id"])
    assert (out["state"], s.count("approvals", {"fix_id": fix["fix_id"], "mode": "auto"})) == (("awaiting_approval", 0) if doubt else ("approved", 1))


@pytest.mark.parametrize("doubt", [None, CONFLICT, SICK], ids=["beyond doubt", "two checks differ", "the certified table was wrong"])
def test_a_brief_on_a_contested_definition_gives_no_figure_that_is_in_doubt(make_world, doubt):
    w = make_world(reruns=True, investigate=True)
    s = w.store
    case = next(c for c, _, v in w.labelled() if v and v["verdict"] == "org_disagrees")
    for claim in (*truth.DOUBTS, "definition_match", "visibility_scoped"):
        s.delete("findings", {"case_id": case["case_id"], "claim": claim})
    for name, value in (("net_of_refunds", 1234.0), ("gross_of_refunds", 5678.0)):
        _find(s, case["case_id"], "definition_match", {"definition": name, "value": value, "is_default": name.startswith("net"), "matches": False})
    if doubt:
        _find(s, case["case_id"], *doubt)
    s.delete("fixes", {"case_id": case["case_id"]})
    brief = next(f for f in steward.draft(Ctx(s, w.cfg, w.platform, case), w.verdict(case["case_id"])) if f["type"] == "decision_brief")["draft"]
    assert "`net_of_refunds` (the default)" in brief and "`gross_of_refunds`" in brief
    assert [f"gives {n}" in brief for n in ("1,234", "5,678")] == [doubt is None] * 2


def test_every_finding_that_can_put_a_figure_in_doubt_is_read_by_the_pages():
    """The pages read only the findings `truth.DOUBTS` names. Leaving one of them out must change what `truth.doubt` says somewhere."""
    rows = [{"claim": c, "value": v} for c, v in (CONFLICT, SICK, ("sql_diff", {"kind": "source", "expected_source": "main.c.d"}), ("source_healthy", {"assets": ["main.a.b"]}), ("visibility_full", {}))]
    boards = [[r for r, k in zip(rows, keep) if k] for keep in itertools.product((0, 1), repeat=len(rows))]
    for b in boards:
        assert truth.doubt({"findings": b}) == truth.doubt({"findings": [r for r in b if r["claim"] in truth.DOUBTS]})
    for claim in truth.DOUBTS:
        assert any(truth.doubt({"findings": b}) != truth.doubt({"findings": [r for r in b if r["claim"] != claim]}) for b in boards), claim
