"""Rulings on a whole metric, and what becomes of a precedent when its ruling changes."""
import pytest

from agents.librarian import agent as librarian
from core import learning, util
from rules import engine, precedents

LEAD, ADMIN, WHY = "lead@example.invalid", "admin@example.invalid", "Agreed by both teams."


def _case(store, cid="c1", claims=("dual_definition", "rating_split"), metric="revenue", domain="finance"):
    values = {"dual_definition": {}, "rating_split": {"follows_team_lines": True}, "source_unhealthy": {"asset": "t"}, "answer_incorrect": {"verified_value": 5.0, "answer_value": 9.0}}
    store.insert("cases", {"case_id": cid, "pattern_key": f"p-{cid}", "metric": metric, "domain": domain, "state": "learn", "planted": False})
    store.insert("findings", [{"finding_id": f"{cid}-{c}", "case_id": cid, "agent": "a", "claim": c, "value": values[c], "confidence": 0.8, "created_at": util.iso()} for c in claims])
    return store.get("cases", cid)


def _rule(store, **kw):
    return precedents.record_ruling(store, "revenue", kw.pop("domain", "finance"), kw.pop("decision", "The certified view stands."), LEAD, WHY, **kw)


def _approve(store, cfg, yes=True):
    p = store.select("proposals", {"kind": "metric_ruling", "state": "proposed"})[0]
    return learning.decide_proposal(store, cfg, p["proposal_id"], ADMIN, yes, WHY)


def test_a_ruling_binds_disputes_about_its_metric_once_an_admin_approves_it(store, cfg):
    case = _case(store)
    pid = _rule(store)
    assert precedents.for_case(store, case) == [] and store.get("precedents", pid)["state"] == "proposed"
    assert _approve(store, cfg)["state"] == "approved"
    held = precedents.for_case(store, case)
    assert [p["precedent_id"] for p in held] == [pid]
    v = engine.decide(store.select("findings", {"case_id": "c1"}), precedents=held)
    assert (v["verdict"], v["rule"], v["precedents"]) == ("org_disagrees", "binding_precedent", [pid])


def test_a_ruling_never_hides_another_cause(store, cfg):
    _rule(store)
    _approve(store, cfg)
    assert precedents.for_case(store, _case(store, "stale", ("answer_incorrect", "source_unhealthy", "dual_definition"))) == []
    assert precedents.for_case(store, _case(store, "other", metric="claims")) == [] and precedents.for_case(store, _case(store, "none", metric=None)) == []
    assert precedents.for_case(store, _case(store, "area", domain="claims")) == []
    assert precedents.for_case(store, {"case_id": "new", "pattern_key": "x", "metric": "revenue", "domain": "finance"}) == []       # nothing is known about it yet


def test_a_refused_ruling_decides_nothing(store, cfg):
    pid = _rule(store)
    with pytest.raises(ValueError):
        _rule(store)                    # one at a time
    _approve(store, cfg, False)
    assert store.get("precedents", pid)["state"] == "rejected" and precedents.for_case(store, _case(store)) == []


def test_the_ruling_in_force_is_the_one_whose_time_it_is(store, cfg, monkeypatch):
    first = _rule(store, domain=None)
    _approve(store, cfg)
    later = _rule(store, domain=None, effective_from=util.ago(days=-10), expires_at=util.ago(days=-20))
    _approve(store, cfg)
    own = _rule(store, effective_from=util.ago(days=-30))
    _approve(store, cfg)
    held = lambda days: (precedents.in_force(store, "revenue", "finance", util.ago(days=-days)) or {}).get("precedent_id")  # noqa: E731
    assert [held(1), held(11), held(21), held(31)] == [first, later, first, own]           # the standing ruling comes back when the one for a limited time ends
    assert precedents.in_force(store, "revenue", "claims", util.ago(days=-1))["precedent_id"] == first
    from datetime import timedelta
    monkeypatch.setattr(util, "_NOW_OVERRIDE", util.now() + timedelta(days=21))
    assert precedents.retire_stale(store) == 1 and store.get("precedents", later)["state"] == "expired" and store.get("precedents", own)["state"] == "active"
    with pytest.raises(ValueError):
        _rule(store, domain="x", effective_from=util.ago(days=1), expires_at=util.ago(days=2))


def test_a_ruling_that_has_already_ended_cannot_be_approved(store, cfg, monkeypatch):
    from datetime import timedelta
    standing = _rule(store)
    _approve(store, cfg)
    late = _rule(store, decision="Gross, for the June close only.", expires_at=util.ago(days=-7))
    monkeypatch.setattr(util, "_NOW_OVERRIDE", util.now() + timedelta(days=9))
    with pytest.raises(ValueError, match="already ended"):
        _approve(store, cfg)
    assert precedents.in_force(store, "revenue", "finance")["precedent_id"] == standing and store.get("precedents", standing)["state"] == "active"
    assert _approve(store, cfg, False)["state"] == "rejected" and store.get("precedents", late)["state"] == "rejected"


def test_a_ruling_for_a_limited_time_does_not_remove_the_standing_one(store, cfg):
    standing = _rule(store)
    _approve(store, cfg)
    june = _rule(store, decision="Gross, for the June close only.", expires_at=util.ago(days=-7))
    _approve(store, cfg)
    held = lambda days: precedents.in_force(store, "revenue", "finance", util.ago(days=-days))["precedent_id"]  # noqa: E731
    assert [held(1), held(8)] == [june, standing]
    new = _rule(store, decision="Net again, for good.")
    _approve(store, cfg)
    assert [held(1), held(8)] == [new, new] and {store.get("precedents", p)["state"] for p in (standing, june)} == {"superseded"}


def test_a_new_ruling_replaces_the_one_on_the_same_metric(store, cfg):
    old = _rule(store)
    _approve(store, cfg)
    new = _rule(store, decision="Bookings stand from now on.")
    _approve(store, cfg)
    assert store.get("precedents", old)["state"] == "superseded" and store.get("precedents", new)["supersedes"] == old
    assert librarian.run(store, cfg)["patterns"] == 0           # a ruling is no question pattern


def test_a_precedent_loses_the_case_whose_verdict_was_replaced(store):
    for cid in ("a", "b"):
        precedents.record(store, {"case_id": cid, "pattern_key": "p", "domain": "d"}, {"verdict": "data_wrong"}, "refreshed")
    store.insert("precedents", {"precedent_id": "bound", "cases": ["a"], "pattern_key": "q", "scope": "pattern", "verdict": "org_disagrees", "decision": "Finance decides.", "binding": True, "state": "active"})
    bound = "bound"
    assert precedents.withdraw(store, "a", "data_wrong", None) == 0
    assert precedents.withdraw(store, "a", "ai_wrong", "wrong_source") == 1
    p = store.select("precedents", {"pattern_key": "p"})[0]
    assert (p["cases"], p["case_count"], p["state"]) == (["b"], 1, "active")
    precedents.withdraw(store, "b", None, None)
    assert store.select("precedents", {"pattern_key": "p"})[0]["state"] == "withdrawn" and store.get("precedents", bound)["state"] == "active"
