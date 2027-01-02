"""What a ruling by a person teaches, what taking it back unteaches, and which change the record supports. Invented cases."""
import random
import time

import pytest

from core import evals, learning, reasoning, stats, util
from core.log import set_setting, setting
from tests.behaviour.desk import Board


def ruled(b, verdict="ai_wrong", sub="wrong_source", outcome="confirmed", domain="sales", rule="r1", who="ann", **v):
    """A closed case whose verdict a person read."""
    c = b.case("learn", domain=domain)
    b.add("turns", turn_id=c["turn_id"], status="ok", question="What was net revenue?")
    b.verdict(c, verdict, sub, rule=rule, reviewer=who, review_outcome=outcome, reviewed_at=util.iso(), **v)
    return c


def finding(b, c, claim, agent, confidence=0.9, **value):
    return b.add("findings", case_id=c["case_id"], agent=agent, claim=claim, confidence=confidence, value=value)


def memory(b, kind=None):
    return {m["scope"]: m["value"] for m in b.store.select("memory", {"kind": kind} if kind else None)}


def learn(b, *cases):
    for c in cases:
        learning.absorb(b.store, b.cfg, c["case_id"])


# ---- what a ruling says ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kw, state, truth", [
    ({}, "known", "ai_wrong:wrong_source"), ({"verdict": "data_wrong", "sub": None}, "known", "data_wrong"), ({"outcome": "overturned"}, "undetermined", None), ({"outcome": None}, "none", None), ({"who": None}, "none", None), ({"verdict": "unresolved", "sub": None}, "undetermined", None)])
def test_what_a_person_said_about_the_cause(kw, state, truth):
    b = Board()
    c = ruled(b, **kw)
    last = b.store.select("verdicts")[0]
    assert learning.ruling(b.store, c, last) == (state, truth) and learning.ruling(b.store, {**c, "planted": True}, last) == ("none", None) and learning.ruling(b.store, c, None) == ("none", None)


@pytest.mark.parametrize("claims, state", [(["answer_correct"], "known"), (["answer_correct", "source_unhealthy"], "undetermined"), (["answer_correct", "answer_incorrect"], "undetermined"), (["note"], "undetermined"), ([], "undetermined")])
def test_nobody_was_at_fault_only_where_the_figure_was_checked(claims, state):
    b = Board()
    c = ruled(b, "unresolved", None)
    for x in claims:
        finding(b, c, x, "verifier")
    assert learning.ruling(b.store, c, b.store.select("verdicts")[0]) == (state, "no_fault" if state == "known" else None)


def test_the_last_ruling_counts():
    b = Board()
    c = ruled(b)
    b.later()
    b.verdict(c, "data_wrong", None, rule="human_review", reviewer="bob", review_outcome="confirmed", reviewed_at=util.iso())
    b.later()
    b.verdict(c, "belief_wrong", None)
    assert learning.last_ruled(b.store, c["case_id"])["verdict"] == "data_wrong" and learning.last_ruled(b.store, "none") is None


def test_a_case_closed_as_not_worth_pursuing_teaches_nothing():
    b = Board()
    c = ruled(b)
    b.store.update("cases", {}, {"note": "closed by a reviewer without further action: duplicate"})
    learn(b, c)
    assert memory(b) == {} and b.store.select("verdicts")[0]["review_outcome"] == learning.DISMISSED
    b = Board()
    c = ruled(b)
    b.store.update("cases", {}, {"note": "closed by a reviewer without further action"}), b.fix(c, state="rejected", reason="not now")
    learn(b, c), learn(b, c)
    assert memory(b) == {} and b.store.select("verdicts")[0]["review_outcome"] == "confirmed" and len(b.log(learning.UNCLEAR)) == 1, "said once"
    b.later().add("activity_log", action="verdict.second_look", subject=c["case_id"])
    learn(b, c)
    assert "prior" in {m["kind"] for m in b.store.select("memory")}


# ---- learning and unlearning ------------------------------------------------------------------------------------------------------
def test_one_case_is_counted_once_in_its_area_and_in_all():
    b = Board()
    c = ruled(b)
    finding(b, c, "answer_incorrect", "verifier", 0.93), finding(b, c, "sql_diff", "forensic", 0.8, kind="source"), finding(b, c, "sql_diff", "odd", 0.99, kind="filter"), finding(b, c, "note", "reader")
    learn(b, c), learn(b, c)
    assert memory(b, "prior") == {"sales": {"ai_wrong:wrong_source": 1}, "*": {"ai_wrong:wrong_source": 1}}
    like = memory(b, "likelihood")
    assert like["verifier"] == {"incorrect": {"ai_wrong:wrong_source": 1}} and like["status"] == {"ok": {"ai_wrong:wrong_source": 1}}
    cal = memory(b, "calibration")
    assert (cal["verifier"]["n"], cal["verifier"]["hits"], cal["verifier"]["bins"]) == (1, 1, {"0.9": [1, 1]}) and cal["verifier"]["brier"] == round(0.07 ** 2, 6) and cal["forensic"]["bins"] == {"0.8": [1, 1]} and "reader" not in cal
    assert len(b.log("memory.absorbed")) == 1 and b.log("memory.absorbed")[0]["detail"] == {"truth": "ai_wrong:wrong_source", "source": "reviewer"}
    assert b.store.select("messages", {"kind": "learn"})[0]["payload"]["n"] == 1


def test_a_ruling_that_changes_is_counted_anew_and_one_taken_back_is_taken_out():
    b = Board()
    one, two = ruled(b), ruled(b, domain=None)
    finding(b, one, "answer_incorrect", "verifier"), finding(b, one, "source_unhealthy", "lineage", 0.95)
    learn(b, one, two)
    assert memory(b, "prior") == {"sales": {"ai_wrong:wrong_source": 1}, "*": {"ai_wrong:wrong_source": 2}} and memory(b, "calibration")["lineage"]["hits"] == 0 and memory(b, "calibration")["lineage"]["bins"] == {"0.9": [0, 1]}
    b.later()
    b.store.update("verdicts", {"case_id": one["case_id"]}, {"review_outcome": "overturned", "reviewed_at": util.iso()})
    b.verdict(one, "data_wrong", None, rule="human_review", reviewer="bob", review_outcome="confirmed", reviewed_at=util.iso())
    learn(b, one)
    assert memory(b, "prior") == {"sales": {"data_wrong": 1}, "*": {"ai_wrong:wrong_source": 1, "data_wrong": 1}} and memory(b, "calibration")["lineage"]["hits"] == 1 and memory(b, "calibration")["verifier"]["hits"] == 0
    lesson = next(iter(memory(b, "lesson").values()))
    assert (lesson["rule"], lesson["said"], lesson["truth"], lesson["cases"]) == ("r1", "ai_wrong:wrong_source", "data_wrong", [one["case_id"]])
    b.later()
    b.store.update("verdicts", {"case_id": one["case_id"], "rule": "human_review"}, {"review_outcome": "overturned", "reviewed_at": util.iso()})
    learn(b, one)
    assert memory(b, "prior") == {"*": {"ai_wrong:wrong_source": 1}} and not memory(b, "lesson") and not memory(b, "calibration") and len(b.log("memory.withdrawn")) == 1


def test_the_counts_are_put_right_whatever_they_said():
    b = Board()
    cases = [ruled(b, domain=d) for d in ("sales", "sales", "crm")]
    learn(b, *cases)
    want = b.store.select("memory", order="memory_id asc")
    assert learning.recount(b.store) == 0
    b.store.update("memory", {"memory_id": "prior:sales"}, {"value": {"data_wrong": 9}}), b.store.update("memory", {"memory_id": "prior:crm"}, {"weight": 7.0}), b.store.delete("memory", {"memory_id": "prior:*"})
    b.store.insert("memory", learning._row("prior", "gone", {"data_wrong": 1}, 1))
    assert learning.recount(b.store) == 4 and b.store.select("memory", order="memory_id asc") == want
    assert {m["scope"]: m["weight"] for m in want if m["kind"] == "prior"} == {"sales": 2.0, "crm": 1.0, "*": 3.0}


def test_the_counts_say_what_was_seen_case_by_case():
    rng, causes, records = random.Random(5), ["data_wrong", "belief_wrong", "ai_wrong:wrong_source"], {}
    for i in range(60):
        records[f"c{i}"] = {"truth": rng.choice(causes), "domain": rng.choice(["sales", "crm", "*"]), "outcomes": {"verifier": rng.choice(["correct", "incorrect"])}, "agents": [["verifier", rng.choice([0.55, 0.9, 1.0, 0.05]), rng.sample(causes, 2)]],
                            "playbook": rng.choice([None, ["sales|thumb_down|ok", rng.choice(["lineage", "verifier"])]]), "lesson": rng.choice([None, ["sig", rng.choice(["r1", "r2"]), "data_wrong"]])}
    rows = learning._counts(records)
    of = lambda **kw: sum(all(r[k] == v for k, v in kw.items()) for r in records.values())  # noqa: E731
    for d in ("sales", "crm"):
        assert rows[f"prior:{d}"]["value"] == {c: of(domain=d, truth=c) for c in causes if of(domain=d, truth=c)} and rows[f"prior:{d}"]["weight"] == of(domain=d)
    assert sum(rows["prior:*"]["value"].values()) == 60 and sum(n for t in rows["likelihood:verifier"]["value"].values() for n in t.values()) == 60 == rows["likelihood:verifier"]["weight"]
    cal = rows["calibration:verifier"]["value"]
    hits = [(r["agents"][0][1], r["truth"] in r["agents"][0][2]) for r in records.values()]
    assert cal["n"] == 60 and cal["hits"] == sum(h for _, h in hits) and abs(cal["brier"] - sum((c - h) ** 2 for c, h in hits)) < 1e-3
    assert cal["bins"] == {k: [sum(h for c, h in hits if c in cs), sum(c in cs for c, _ in hits)] for k, cs in (("0.5", (0.55,)), ("0.9", (0.9, 1.0)), ("0.0", (0.05,)))}
    booked = [r for r in records.values() if r["playbook"]]
    book = rows["playbook:sales|thumb_down|ok"]["value"]
    assert book["n"] == len(booked) == sum(book["decisive"].values()) == sum(book["truth"].values()) and book["decisive"]["lineage"] == sum(r["playbook"][1] == "lineage" for r in booked)
    told = [r["lesson"] + [r["truth"]] for r in records.values() if r["lesson"]]
    lesson = rows["lesson:sig"]["value"]
    votes = lambda rule, truth: sum(t[1] == rule and t[3] == truth for t in told)  # noqa: E731
    assert votes(lesson["rule"], lesson["truth"]) == max(votes(r, c) for r in ("r1", "r2") for c in causes) and len(lesson["by_case"]) == len(told) and len(lesson["cases"]) == min(20, len(told))


def test_evidence_that_expired_is_not_unlearned():
    b = Board()
    c = ruled(b)
    finding(b, c, "answer_incorrect", "verifier")
    learn(b, c)
    before = memory(b)
    b.store.delete("findings", {"case_id": c["case_id"]}), b.store.delete("turns", {"turn_id": c["turn_id"]})
    learn(b, c)
    assert memory(b) == before and len(b.log("memory.absorbed")) == 1


def test_which_experiment_settled_it():
    b = Board()
    c = ruled(b)
    for step, (after, entropy) in enumerate([(None, 3.0), ("lineage", 2.9), ("verifier", 1.0), ("not an agent", 0.1), ("reader", 0.05)]):
        b.add("beliefs", case_id=c["case_id"], step=step, after=after, entropy=entropy)
    learn(b, c)
    key = "sales|thumb_down|ok"
    assert memory(b, "playbook") == {key: {"n": 1, "decisive": {"verifier": 1}, "truth": {"ai_wrong:wrong_source": 1}}}
    assert learning.playbook(b.store, c, "ok") is None, "once is no habit"
    for value, first in (({"n": 2, "decisive": {"verifier": 2}}, "verifier"), ({"n": 2, "decisive": {"verifier": 1, "lineage": 1}}, None), ({"n": 5, "decisive": {"verifier": 2, "lineage": 3}}, "lineage")):
        b.store.update("memory", {"memory_id": f"playbook:{key}"}, {"value": value})
        assert learning.playbook(b.store, c, "ok") == first and learning.playbook(b.store, c, "failed_other") is None and learning.playbook(b.store, {**c, "domain": "crm"}, "ok") is None


def test_the_confidence_an_agent_has_earned():
    b = Board()
    assert learning.ceiling(b.store, "verifier") is None
    for n, hits, earned in ((7, 7, None), (8, 4, 0.6), (8, 8, 0.99), (10, 0, 0.1)):
        learning._put(b.store, "calibration", "verifier", {"n": n, "hits": hits})
        assert learning.ceiling(b.store, "verifier") == (earned if earned is None else pytest.approx(earned)) and learning.ceiling(b.store, "nobody") is None
    assert learning.ceiling(b.store, "verifier", minimum=11) is None


def test_the_record_of_the_agents_is_read_again_after_a_while(monkeypatch):
    b, clock = Board(), [time.monotonic()]
    monkeypatch.setattr(learning.time, "monotonic", lambda: clock[0])
    learning._put(b.store, "calibration", "verifier", {"n": 10, "hits": 5})
    assert learning.ceiling(b.store, "verifier") == pytest.approx(0.6)
    b.store.update("memory", {}, {"value": {"n": 10, "hits": 2}})       # written by another process
    clock[0] += learning.RECORD_SECONDS - 1
    assert learning.ceiling(b.store, "verifier") == pytest.approx(0.6)
    clock[0] += 2
    assert learning.ceiling(b.store, "verifier") == pytest.approx(0.3) and learning.ceiling(Board().store, "verifier") is None, "another store has a record of its own"


def test_a_lesson_warns_of_the_same_mistake_only():
    b = Board()
    seen = {"verifier": "correct", "source": "healthy", "visibility": "full"}
    learning._put(b.store, "lesson", learning.signature(seen), {"rule": "r1", "said": "no_fault", "truth": "data_wrong", "cases": ["c1"]})
    assert learning.lesson_for(b.store, seen, "no_fault")["cases"] == ["c1"] and learning.lesson_for(b.store, {**seen, "visibility": "scoped"}, "no_fault"), "what a person may see is no part of the signature"
    assert learning.lesson_for(b.store, seen, "belief_wrong") is None and learning.lesson_for(b.store, {**seen, "source": "unhealthy"}, "no_fault") is None
    b.store.update("memory", {}, {"value": {"said": "no_fault", "truth": "no_fault"}})
    assert learning.lesson_for(b.store, seen, "no_fault") is None
    assert learning.signature({}) == "" and len(learning.signature({v: "x" for v in reasoning.LIKELIHOOD}).split("|")) == 14


@pytest.mark.parametrize("claim, value, means", [
    ("answer_incorrect", {}, {"ai_wrong:wrong_source", "ai_wrong:should_have_asked"}), ("answer_correct", {}, {"data_wrong", "belief_wrong", "org_disagrees", "no_fault"}), ("context_cause", {"sub_cause": "tool_error"}, {"ai_wrong:tool_error"}), ("context_cause", {}, None), ("source_unhealthy", {}, {"data_wrong"}),
    ("sql_diff", {"kind": "window"}, {"ai_wrong:wrong_time_window"}), ("sql_diff", {"kind": "other"}, None), ("unit_or_scale_mismatch", {"stated": "wrong"}, {"ai_wrong:presentation_error"}), ("unit_or_scale_mismatch", {"stated": "right"}, None), ("context_lost", {}, {"ai_wrong:lost_context"}), ("context_overcarried", None, {"ai_wrong:lost_context"}),
    ("deep_dive", {"outcome": "supports", "hypothesis": "data_wrong"}, {"data_wrong"}), ("deep_dive", {"outcome": "refutes", "hypothesis": "data_wrong"}, None), ("dual_definition", {}, {"org_disagrees"}), ("note", {}, None)])
def test_what_a_finding_commits_its_agent_to(claim, value, means):
    got = learning.implied({"claim": claim, "value": value})
    assert (got is None) == (means is None) and (means is None or means <= set(got) and len(got) >= len(means)) and (means is None or claim == "answer_incorrect" or set(got) == means)


# ---- the whole memory ------------------------------------------------------------------------------------------------------------------
def test_a_sweep_learns_what_is_new_and_a_rebuild_learns_all_again():
    b = Board()
    cases = [ruled(b), ruled(b, "data_wrong", None), b.case("review")]
    out = learning.sweep(b.store, b.cfg)
    assert out["absorbed"] == 2 and out["memory"] == b.store.count("memory") > 2 and learning.sweep(b.store, b.cfg)["absorbed"] == 0 and setting(b.store, "memory.version") == learning.MEMORY_VERSION
    want = memory(b)
    b.store.insert("memory", learning._row("absorbed", "a case that is gone", {"truth": "data_wrong", "domain": "x", "outcomes": {}, "agents": [], "ruled": []}, 1))
    assert learning.rebuild(b.store, b.cfg) == 2 and memory(b) == want and b.log("memory.rebuilt")[-1]["detail"] == {"cases": 2, "version": learning.MEMORY_VERSION}
    assert learning.upgrade(b.store, b.cfg) is None
    set_setting(b.store, "memory.version", learning.MEMORY_VERSION - 1, "x")
    assert learning.upgrade(b.store, b.cfg) == 2 and setting(b.store, "memory.version") == learning.MEMORY_VERSION and learning.upgrade(Board().store, b.cfg) == 0
    assert len(cases) == 3


# ---- what the record supports ------------------------------------------------------------------------------------------------------------
def test_a_rate_from_a_sample_where_each_stands_for_several():
    assert learning.weighted_rate([]) == {"n": 0, "wrong": 0, "rate": 0.0, "lower": 0.0, "upper": 1.0}
    even = learning.weighted_rate([(True, 3.0)] * 2 + [(False, 3.0)] * 18)
    assert (even["n"], even["wrong"], even["rate"]) == (20, 2, 0.1) and even["upper"] == round(stats.upper(2, 20), 4) and even["lower"] == round(stats.lower(2, 20), 4)
    uneven = learning.weighted_rate([(True, 9.0), (False, 1.0), (False, 1.0)])
    assert uneven["rate"] == round(9 / 11, 4) and uneven["upper"] - uneven["lower"] > 0.8, "one of three counts for nearly all: that is hardly more than one observation"


def skipped(b, rule="r1", confidence=0.8, wrong=False, n=1, skipped=True, **kw):
    for _ in range(n):
        ruled(b, rule=rule, confidence=confidence, outcome="overturned" if wrong else "confirmed", skipped_review=skipped, review_reasons=[], **kw)


def proposals(b, kind):
    return b.store.select("proposals", {"kind": kind})


@pytest.mark.parametrize("right, wrong, asked", [(2, 2, True), (3, 1, False), (1, 2, False), (8, 2, True), (9, 2, False), (0, 4, True)])
def test_a_rule_that_is_often_overturned_is_put_under_review(right, wrong, asked):
    b = Board()
    skipped(b, n=right, confidence=0.97), skipped(b, n=wrong, wrong=True, confidence=0.97), skipped(b, "other", 0.97, n=5), skipped(b, "human_review", 0.97, True, n=6), skipped(b, "r1", 0.97, True, n=3, skipped=False)
    for n in range(5):          # enough people asked about the subject for everybody to see its cases
        b.add("turns_redacted", person_hash=f"p{n}", question="q", time="2020-01-01T00:00:00.000Z")
    b.store.update("turns_redacted", {}, {"domain": "sales"})
    n = learning.propose(b.store, b.cfg)
    got = proposals(b, "rule_review")
    assert n == len(got) == asked
    if asked:
        p = got[0]
        assert (p["target"], p["change"], p["evidence"], p["state"], p["proposed_by"]) == ("r1", {"always_review": True}, {"reviewed": right + wrong, "overturned": wrong}, "proposed", "friday") and p["replay"] == {"cases": right + wrong, "extra_reviews": right + wrong, "overturns_caught": wrong, "overturns_seen": wrong}
        assert learning.propose(b.store, b.cfg) == 0
        b.store.update("proposals", {}, {"state": "rejected"})
        assert learning.propose(b.store, b.cfg) == 0, "what was decided is not brought back"
        b.store.delete("proposals", {"kind": "rule_review"}), set_setting(b.store, "rules.always_review", ["r1"], "x")
        assert learning.propose(b.store, b.cfg) == 0


def test_two_escapes_raise_the_threshold_to_where_the_rest_is_right():
    b = Board()
    now = b.cfg.threshold("review_confidence", 0.7)
    skipped(b, confidence=now + 0.04, wrong=True), skipped(b, confidence=0.9, n=60)
    assert learning.propose(b.store, b.cfg) == 0, "one is an accident"
    skipped(b, "r2", confidence=now + 0.07, wrong=True), skipped(b, "r3", confidence=now - 0.02, skipped=False, n=3), skipped(b, "r3", confidence=now + 0.05, n=4), skipped(b, "r4", confidence=0.96, wrong=True)
    assert learning.propose(b.store, b.cfg) == 1
    p = proposals(b, "threshold")[0]
    assert p["target"] == "review_confidence" and p["change"] == {"from": now, "to": round(now + 0.08, 2)} and len(p["evidence"]["escaped_overturns"]) == 2 and p["evidence"]["looked_at"] == 67
    assert p["replay"] == {"cases": 70, "extra_reviews": 6, "overturns_caught": 2, "overturns_seen": 2, "target": b.cfg.threshold("escape_target", learning.ESCAPE_TARGET)}


def test_checking_less_takes_proof():
    b = Board()
    now = b.cfg.threshold("review_confidence", 0.7)
    skipped(b, confidence=0.9, n=400)
    assert learning.propose(b.store, b.cfg) == 0, "without a random sample nothing is shown"
    for v in b.store.select("verdicts"):
        b.add("audit_samples", verdict_id=v["verdict_id"], probability=0.5)
    assert learning.propose(b.store, b.cfg) == 0, "nothing was seen below the threshold"
    skipped(b, "r2", confidence=round(now - 0.03, 2), skipped=False, n=5), skipped(b, "r2", confidence=round(now - 0.08, 2), skipped=False, wrong=True, n=40)
    assert learning.propose(b.store, b.cfg) == 1
    p = proposals(b, "threshold")[0]
    assert p["change"] == {"from": now, "to": round(now - 0.05, 2)} and p["evidence"]["shown"]["n"] == 405 and p["evidence"]["shown"]["upper"] <= p["evidence"]["target"] and p["replay"]["extra_reviews"] == -5


# ---- a person decides --------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def scored(monkeypatch):
    calls = []
    result = {"passed": True, "reasons": [], "metrics": {"n": 3}, "baseline": {}, "changes": []}
    monkeypatch.setattr(evals, "freeze", lambda *a, **k: None)
    monkeypatch.setattr(evals, "run", lambda store, cfg, title, subject, **k: calls.append(k) or result)
    return calls, result


def ask(b, kind="rule_review", target="r1", change=None):
    learning._propose(b.store, kind, target, change or {"always_review": True}, {}, {"cases": 4})
    return b.store.select("proposals", {"state": "proposed"})[0]


def test_a_decision_on_a_change(scored):
    calls, result = scored
    b = Board()
    set_setting(b.store, "rules.always_review", ["r9"], "x")
    p = ask(b)
    for bad in ("", "too short", None, "  123456789  "):
        with pytest.raises(ValueError):
            learning.decide_proposal(b.store, b.cfg, p["proposal_id"], "ann", True, bad)
    with pytest.raises(ValueError):
        learning.decide_proposal(b.store, b.cfg, "none", "ann", True, "long enough a reason")
    done = learning.decide_proposal(b.store, b.cfg, p["proposal_id"], "ann", True, " 1234567890 ")
    assert (done["state"], done["decided_by"], done["reason"], done["decided_at"]) == ("approved", "ann", "1234567890", util.iso()) and setting(b.store, "rules.always_review") == ["r1", "r9"] and calls[-1]["review_rules"] == ["r1", "r9"] and calls[-1]["threshold"] is None
    assert b.log("proposal.approved")[0]["detail"]["target"] == "r1" and b.log("proposal.approved")[0]["actor"] == "ann"
    with pytest.raises(ValueError):
        learning.decide_proposal(b.store, b.cfg, p["proposal_id"], "ann", True, "long enough a reason")
    p = ask(b, target="r5")
    assert learning.decide_proposal(b.store, b.cfg, p["proposal_id"], "ann", False, "not needed at all")["state"] == "rejected" and setting(b.store, "rules.always_review") == ["r1", "r9"] and len(calls) == 1 and b.log("proposal.rejected")


def test_a_change_that_scores_worse_cannot_be_approved(scored):
    calls, result = scored
    b = Board()
    set_setting(b.store, "thresholds", {"other": 1}, "x")
    p = ask(b, "threshold", "review_confidence", {"from": 0.7, "to": 0.8})
    result.update(passed=False, reasons=["more escapes"])
    with pytest.raises(ValueError, match="more escapes"):
        learning.decide_proposal(b.store, b.cfg, p["proposal_id"], "ann", True, "long enough a reason")
    assert b.store.select("proposals")[0]["state"] == "proposed" and setting(b.store, "thresholds") == {"other": 1}
    result.update(passed=True)
    learning.decide_proposal(b.store, b.cfg, p["proposal_id"], "ann", True, "long enough a reason")
    assert setting(b.store, "thresholds") == {"other": 1, "review_confidence": 0.8} and calls[-1]["threshold"] == 0.8 and {"review_confidence": 0.8} in [x["detail"].get("value") for x in b.log("setting.changed")]


def test_another_set_of_rules_and_the_way_back(scored):
    from rules import engine
    calls, result = scored
    b = Board()
    shipped = engine.load_rules()
    with pytest.raises(ValueError):
        learning.propose_rule_set(b.store, b.cfg, shipped)
    result.update(metrics={"n": 9, "accuracy": 0.9}, baseline={"n": 9, "accuracy": 0.8}, changes=[{"review": 1, "review_now": 0, "escapes_now": True, "escapes": False}, {"review": 0, "review_now": 0, "escapes_now": True, "escapes": False}, {"review": 1, "review_now": 0, "escapes_now": True, "escapes": True}, {"review": 0, "review_now": 1, "escapes_now": False, "escapes": False}])
    new = {**shipped, "version": "test-2"}
    assert learning.propose_rule_set(b.store, b.cfg, new, "ann", ["wrong_filter"]) == 1 and learning.propose_rule_set(b.store, b.cfg, new, "ann", ["wrong_filter"]) == 0
    p = proposals(b, "rule_set")[0]
    assert p["evidence"]["now"]["accuracy"] == 0.8 and p["evidence"]["then"]["accuracy"] == 0.9 and (p["replay"]["cases"], p["replay"]["extra_reviews"], p["replay"]["overturns_caught"], p["replay"]["overturns_seen"]) == (9, 1, 2, 3)
    assert "rules" not in b.log("proposal.made")[0]["detail"]["change"]
    learning.decide_proposal(b.store, b.cfg, p["proposal_id"], "ann", True, "long enough a reason")
    assert engine.active_rules(b.store)["version"] == "test-2" and setting(b.store, "rules.sub_causes") == ["wrong_filter"]
    # the way back is scored and never refused
    result.update(passed=False, reasons=["worse"])
    assert learning.propose_rollback(b.store, b.cfg, "ann") == 1
    back = b.store.select("proposals", {"state": "proposed"})[0]
    assert back["change"]["back"] is True and back["change"]["to"] == shipped["version"]
    learning.decide_proposal(b.store, b.cfg, back["proposal_id"], "ann", True, "long enough a reason")
    assert engine.active_rules(b.store)["version"] == shipped["version"] and setting(b.store, "rules.sub_causes") == []
    b.store.delete("proposals", {"kind": "rule_set"})
    learning.propose_rule_set(b.store, b.cfg, new, "ann", [])
    with pytest.raises(ValueError, match="worse"):
        learning.decide_proposal(b.store, b.cfg, b.store.select("proposals", {"state": "proposed"})[0]["proposal_id"], "ann", True, "long enough a reason")
