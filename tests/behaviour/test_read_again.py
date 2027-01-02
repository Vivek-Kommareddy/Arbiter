"""The nightly reading of old cases by the agents of today, the model that has to earn its place as a judge, what the Librarian counts, and
how much a question mattered."""
from datetime import timedelta

import pytest

from agents.librarian import agent as librarian
from agents.tracer.agent import Tracer
from core import evals, judge, learning, llm, stats, util
from core.log import set_setting, setting
from tests.behaviour.desk import START, Board
from tests.investigators.b1_desk import desk


def at(**kw):
    return util.iso(START + timedelta(**kw))


# ---- old cases read by the agents of today ---------------------------------------------------------------------------------------
def found(agent="reader", claim="stated", **value):
    return {"agent": agent, "claim": claim, "value": value, "confidence": 0.9, "agent_version": "1"}


class Night:
    """Labelled cases with what was found then (`old`) and what each agent finds now (`new`). A case is right when a finding says so."""
    def __init__(self, monkeypatch):
        self.b, self.now = Board(), {}
        says = lambda i, word: any((f["value"] or {}).get(word) for f in i["findings"])  # noqa: E731

        def score(items, *setup):
            right, loose = [i["item_id"] for i in items if says(i, "right")], [i["item_id"] for i in items if says(i, "loose")]
            return {"right_ids": right, "escaped_ids": loose, "n": len(items), "accuracy": len(right) / max(1, len(items)), "cause_accuracy": 0, "escaped": 0, "escaped_rate": 0, "review_rate": 0, "decided_as": {}}
        monkeypatch.setattr(evals, "score", score), monkeypatch.setattr(evals, "_read_again", lambda store, cfg, platform, case, findings: {**{a: [] for a in (*evals.FREE, "figure")}, **self.now[case["case_id"]]})
        monkeypatch.setattr(learning, "implied", lambda f: (f["value"] or {}).get("points"))

    def case(self, old, **new):
        c = self.b.case("closed")
        self.b.add("turns", turn_id=c["turn_id"], question="q", answer="1")
        self.now[c["case_id"]] = new
        return self.b.add("eval_set", case_id=c["case_id"], label="data_wrong", source="reviewer", findings=old, frozen_at=at(minutes=self.b.n))

    def read(self, **kw):
        return evals.evidence_replay(self.b.store, self.b.cfg, None, **kw)


@pytest.fixture()
def night(monkeypatch):
    return Night(monkeypatch)


def test_a_night_on_which_nothing_changed(night):
    empty = night.read()
    assert empty["passed"] and empty["metrics"]["n"] == 0 and night.b.store.count("eval_runs") == 0 and len(empty["reasons"]) == 1
    same = found(right=1, n=2.0)
    for _ in range(3):
        night.case([same], reader=[found(right=1, n=2.0 + 1e-12, more="a new field")])
    got = night.read()
    assert got["passed"] and "3" in got["reasons"][0] and got["reasons"] != empty["reasons"] and not any(any(t.values()) for t in got["metrics"]["agents"].values()) and night.b.store.get("eval_runs", got["run_id"])["subject"] == "evidence" and night.b.log("eval.evidence")[0]["detail"] == {"passed": True, "n": 3, "changed": {}}
    assert "items" not in got and "decided_as" not in got["metrics"] and [f["value"]["n"] for i in night.read(keep=True, save=False)["items"] for f in i["findings"]] == [2.0 + 1e-12] * 3 and night.b.store.count("eval_runs") == 1


def test_only_cases_whose_turn_is_still_there(night):
    a, b, c = (night.case([found(right=1)], reader=[found(right=1)]) for _ in range(3))
    night.b.store.delete("turns", {"turn_id": night.b.store.get("cases", b["case_id"])["turn_id"]})
    assert night.read(save=False)["metrics"]["n"] == 2 and [i["item_id"] for i in night.read(save=False, keep=True, limit=1)["items"]] == [c["item_id"]], "the newest ones first"


@pytest.mark.parametrize("lost, passed", [(1, True), (2, False)])
def test_cases_that_are_no_longer_decided_right(night, lost, passed):
    """Two in a hundred may be: the tolerance is a share, and one of fifty is exactly within it."""
    assert evals.TOLERANCE == 0.02
    for k in range(50):
        night.case([found("forensic", right=1)], forensic=[found("forensic", right=1)] if k >= lost else [found("forensic")])
    got = night.read()
    assert got["passed"] is passed and len(got["metrics"]["lost"]) == lost and got["metrics"]["agents"]["forensic"]["changed"] == lost == got["metrics"]["agents"]["forensic"]["on_right_cases"] and (passed or any("2 of 50" in r for r in got["reasons"]))


def test_one_wrong_verdict_that_would_skip_review_is_enough(night):
    for k in range(60):
        night.case([found()], reader=[found(loose=1) if k == 0 else found()])
    got = night.read()
    assert not got["passed"] and len(got["reasons"]) == 1 and "1 case" in got["reasons"][0] and night.b.log("eval.evidence")[0]["detail"] == {"passed": False, "n": 60, "changed": {"reader": 1} if got["metrics"]["agents"]["reader"]["changed"] else {}}


def test_evidence_that_points_elsewhere(night):
    label, other = {"points": ["data_wrong"]}, {"points": ["belief_wrong"]}
    for old, new in ((label, other), (label, other), (other, label), (other, other), (label, label)):
        night.case([found(**old)], reader=[found(**new)])
    got = night.read()
    t = got["metrics"]["agents"]["reader"]
    assert (t["lost"], t["gained"], t["changed"], t["crashed"]) == (2, 1, 3, 0) and not got["passed"] and "2" in got["reasons"][0] and "1" in got["reasons"][0]


def test_reading_right_cases_differently_without_gain(night):
    for k in range(10):
        night.case([found(right=1, n=1)], reader=[found(right=1, n=1 + (k == 0))])
    got = night.read()
    assert got["metrics"]["agents"]["reader"]["on_right_cases"] == 1 and not got["passed"] and got["metrics"]["lost"] == []
    better = Night.__new__(Night)
    better.b, better.now = Board(), night.now
    for k in range(10):
        better.case([found(right=1, n=1)], reader=[found(right=1, n=2, points=["data_wrong"])] if k == 0 else [found(right=1, n=1)])
    assert better.read()["passed"] and better.read()["metrics"]["agents"]["reader"] == {"changed": 1, "lost": 0, "gained": 1, "crashed": 0, "on_right_cases": 0} and "reader in 1" in better.read()["reasons"][0]


def test_an_agent_that_cannot_read(night):
    for k in range(60):
        night.case([found(n=1)], reader=None if k == 0 else [found(n=1)])
    got = night.read()
    assert not got["passed"] and got["metrics"]["agents"]["reader"]["crashed"] == 1 and got["reasons"][0].startswith("reader")
    with pytest.raises(ValueError) as e:
        evals.accept_evidence(night.b.store, night.b.cfg, None, "ann", "long enough a reason")
    assert "reader" in str(e.value) and night.b.log("eval.evidence_accepted") == []


@pytest.mark.parametrize("differs, among, passed", [(1, 2, True), (2, 10, True), (2, 9, False), (3, 10, False)])
def test_an_agent_that_counts_reactions_may_see_more_of_them(night, differs, among, passed):
    """New reactions explain a few differences. More than one case in five is a fault, and one alone never is."""
    for k in range(among):
        night.case([found("tracer", "impact", shared=True, right=1)], tracer=[found("tracer", "impact", shared=k >= differs, right=1)])
    got = night.read()
    assert got["passed"] is passed and got["metrics"]["agents"]["tracer"]["changed"] == differs


@pytest.mark.parametrize("old, new, same", [({"n": 2}, {"n": 3}, True), ({"n": 2}, {"n": 2}, True), ({"n": 2}, {"n": 1}, False), ({"n": 2}, {}, False), ({"n": None}, {}, True), ({"l": ["a"]}, {"l": ["b", "a"]}, True), ({"l": ["a"]}, {"l": ["b"]}, False), ({"l": ["a"]}, {"l": None}, False), ({"b": True}, {"b": False}, False),
                                            ({"b": False}, {"b": True}, False), ({"s": "x"}, {"s": "y"}, False), ({"similar_turns": 9}, {"similar_turns": 1}, True), ({"ratings": 9}, {"ratings": 1}, True)])
def test_what_a_count_may_become(old, new, same):
    f = lambda v: found("tracer", "impact", **v)  # noqa: E731
    assert evals._reads_differently("tracer", [f(old)], [f(new)]) is (not same)
    assert evals._reads_differently("reader", [f(old)], [f(new)]) is (any(new.get(k) != v for k, v in old.items())) and evals._reads_differently("reader", [f(old)], []) and evals._reads_differently("reader", [], [f(old)]) and not evals._reads_differently("reader", [], [])


def test_keeping_the_new_reading(night):
    a, b = night.case([found(n=1), found("lineage", "source_healthy")], reader=[found(n=2)]), night.case([found(n=1)], reader=[found(n=1)])
    with pytest.raises(ValueError):
        evals.accept_evidence(night.b.store, night.b.cfg, None, "ann", " too short ")
    assert evals.accept_evidence(night.b.store, night.b.cfg, None, "ann", "ten chars.") == 1
    kept = night.b.store.get("eval_set", a["item_id"])
    assert [(f["agent"], f["value"]) for f in kept["findings"]] == [("reader", {"n": 2}), ("lineage", {})] and kept["label"] == "data_wrong" and night.b.store.get("eval_set", b["item_id"])["findings"] == b["findings"], "what other agents found stands where it stood"
    assert night.b.log("eval.evidence_accepted")[0]["detail"] == {"cases": 1, "changed": {"reader": 1}, "reason": "ten chars."} and night.read()["metrics"]["agents"]["reader"]["changed"] == 0


def test_the_figure_of_an_answer_is_read_again():
    """The check of then stands; only what the answer says is read anew."""
    c = desk(answer="It was 1,000.")
    old = [found("verifier", "answer_incorrect", answer_value=500.0, verified_value=1000.0), found("verifier", "answer_correct", answer_value=500.0, verified_value=500.0), found("verifier", "answer_incorrect", verified_value=5.0), found("lineage", "source_healthy")]
    got = evals._read_again(c.store, c.cfg, c.platform, c.case, old)["figure"]
    assert [(f["claim"], f["value"]["answer_value"]) for f in got] == [("answer_correct", 1000.0), ("answer_incorrect", 1000.0)]
    silent = desk(answer="Nothing to say.")
    assert [(f["claim"], f["value"]) for f in evals._read_again(silent.store, silent.cfg, silent.platform, silent.case, old)["figure"]] == [("answer_unverifiable", {"reason": "no_number"})] * 2


def test_what_a_night_says(monkeypatch):
    b = Board()
    result = {"passed": False, "reasons": ["rules"], "metrics": {"n": evals.MIN_ITEMS, "accuracy": 0.5, "escaped": 1}, "run_id": "r1"}
    evidence = {"passed": False, "reasons": ["agents"], "run_id": "r2"}
    monkeypatch.setattr(evals, "freeze", lambda *a: 3), monkeypatch.setattr(evals, "run", lambda *a, **k: result), monkeypatch.setattr(evals, "evidence_replay", lambda *a: evidence)
    assert evals.nightly(b.store, b.cfg) == {"set": 3, "passed": False, "accuracy": 0.5, "escaped": 1, "reasons": ["rules"]} and [a["subject"] for a in b.alerts("eval_regression")] == ["r1"] and "rules" not in b.alerts()[0]["message"] and "page Quality" in b.alerts()[0]["message"]
    got = evals.nightly(b.store, b.cfg, object())
    assert got["evidence"] == {"passed": False, "reasons": ["agents"]} and {a["subject"] for a in b.alerts()} == {"r1", "r2"}
    quiet = Board()
    result["metrics"]["n"], evidence["passed"] = evals.MIN_ITEMS - 1, True
    evals.nightly(quiet.store, quiet.cfg, object())
    assert quiet.alerts() == [], "too few labels to judge is no alarm"


# ---- the model judge -------------------------------------------------------------------------------------------------------------------
GOOD = {"n": 20, "agreement": 0.9, "lower": 0.8, "kinds": {"pass": 5, "fail": 5}}


@pytest.mark.parametrize("change, earned", [({}, True), ({"n": 19}, False), ({"agreement": 0.899}, False), ({"lower": 0.799}, False), ({"kinds": {"pass": 15, "fail": 4}}, False), ({"kinds": {}}, False), ({"kinds": None}, False)])
def test_a_judge_earns_its_place(change, earned):
    b = Board(model_judge=True)
    assert not judge.earned(b.store)
    set_setting(b.store, "judge.calibration", {**GOOD, **change}, "judge")
    assert judge.earned(b.store) is earned


def test_when_the_model_is_asked(monkeypatch):
    asked = []
    monkeypatch.setattr(llm, "ask", lambda store, cfg, platform, agent, case_id, purpose, text, data, schema: asked.append(data) or ({"states_value": said}, None))
    read = lambda b, answer="5 or so": judge.read(b.store, b.cfg, None, "case_1", answer, 5.0, 0.02)  # noqa: E731
    on, off = Board(model_judge=True), Board()
    for b in (on, off):
        said = "yes"
        assert read(b) == "unknown"
        set_setting(b.store, "judge.calibration", GOOD, "judge")
    assert read(off) == "unknown" and read(on, "") == "unknown" and asked == []
    for said, verdict in (("yes", "pass"), ("no", "fail"), ("unsure", "unknown"), (None, "unknown")):
        assert read(on) == verdict
    assert len(asked) == 4 and asked[0]["EXPECTED"] == 5.0 and len(read(on, "x" * 3000) and asked[-1]["ANSWER"]) <= 2000


@pytest.mark.parametrize("right, wrong, n, kinds", [(40, 40, 40, (20, 20)), (40, 5, 40, (35, 5)), (3, 40, 40, (3, 37)), (4, 4, 8, (4, 4)), (0, 0, 0, (0, 0))])
def test_a_judge_is_tried_on_right_and_wrong_answers(monkeypatch, right, wrong, n, kinds):
    b = Board(model_judge=True, hosted_models=True)
    for k in range(right + wrong):
        b.add("reruns", judge="pass" if k < right else "fail", answer="yes" if k < right else "no", expected_value=1.0, created_at=at(seconds=k))
    b.add("reruns", judge="unknown", answer="x", expected_value=1.0), b.add("reruns", judge="pass", answer="", expected_value=1.0), b.add("reruns", judge="pass", answer="x", expected_value=None)
    said = lambda data: data["ANSWER"]  # noqa: E731
    monkeypatch.setattr(llm, "ask", lambda store, cfg, platform, agent, case_id, purpose, text, data, schema: ({"states_value": said(data)}, None))
    got = judge.calibrate(b.store, b.cfg, None)
    assert (got["n"], (got["kinds"]["pass"], got["kinds"]["fail"]), got["agreement"]) == (n, kinds, 1.0 if n else 0.0) and got["earned"] is (min(kinds) >= 5 and n >= 20) and setting(b.store, "judge.calibration") == got and got["lower"] == round(stats.lower(n, n), 3)
    said = lambda data: "yes"  # noqa: E731
    always = judge.calibrate(b.store, b.cfg, None)
    assert always["agreement"] == (round(kinds[0] / n, 3) if n else 0.0) and (not wrong or not always["earned"]), "a judge that always says yes does not pass"


# ---- the Librarian ---------------------------------------------------------------------------------------------------------------------------
def test_what_the_librarian_counts():
    b = Board()
    rule = lambda key, n=1, domain="finance", sub="wrong_source", **kw: b.add("precedents", **{"pattern_key": key, "domain": domain, "verdict": "ai_wrong", "sub_cause": sub, "case_count": n, "state": "active", "last_seen": at(hours=-(n or 0)), "decided_at": at(), "scope": "pattern", **kw})  # noqa: E731
    rule("k1", 2), rule("k1", 1), rule("k2", 4), rule("k3", 3, sub=None), rule("k4", None, None, None), rule("m", 99, scope="metric", metric="margin"), rule("k9", 99, state="retired")
    for k in range(13):
        rule(f"n{k:02d}", 1, "sales")
    make = lambda state, owner=None, **kw: b.case(state, **{"owner": owner, "closed_at": None, "opened_at": at(hours=-1), **kw})  # noqa: E731
    top = [make("act", "ann", priority=p, opened_at=at(hours=-h)) for p, h in ((0.2, 24), (0.9, 25), (0.5, 1), (None, 1))]
    make("review", "ann", priority=0.1, cause=None), make("close", "ann", closed_at=at(hours=-24)), make("learn", "ann", closed_at=at(hours=-24, seconds=-1)), make("act"), make("act", domain=None)
    b.fix(top[0], state="awaiting_approval"), b.fix(top[0], state="approved")
    got = librarian.run(b.store, b.cfg)
    patterns = setting(b.store, "memory.patterns")
    assert [(p["domain"], p["sub_cause"], p["cases"]) for p in patterns] == [("sales", "wrong_source", 13), ("finance", "wrong_source", 7), ("finance", None, 3), ("unknown", None, 1)] and patterns[1]["signatures"] == ["k1", "k2"] and patterns[1]["last_seen"] == at(hours=-1) and len(patterns[0]["signatures"]) == 12 and patterns[3]["last_seen"] == at()
    ann, *others = got["owners"]
    assert (ann["owner"], ann["open"], ann["waiting_review"], ann["opened"], ann["closed"]) == ("ann", 5, 1, 6, 1) and [t["case_id"] for t in ann["top"]] == [top[1]["case_id"], top[2]["case_id"], top[0]["case_id"]] and {o["owner"] for o in others} == {"finance", "unassigned"} and ann["top"][0]["priority"] == 0.9
    assert (got["date"], got["patterns"], got["awaiting_approval"]) == (at()[:10], 4, 1) and setting(b.store, "digest.latest") == got and b.log("librarian.run")[0]["detail"] == {"patterns": 4, "retired": got["retired"], "owners": 3}


# ---- how much it mattered ------------------------------------------------------------------------------------------------------------------------
def traced(signals=(), same=(), **case):
    """The Tracer on a case; `same`: who else asked this, as (person, team, thumb, minute)."""
    c = desk(case={"turn_ids": ["t1", "t2"], **case})
    for turn, more in signals:
        c.store.insert("signals", {"turn_id": turn, **more})
    for n, (person, team, thumb, minute) in enumerate(same):
        c.store.insert("turns_redacted", {"turn_id": f"s{n}", "pattern_key": "k", "team": team, "person_hash": person, "time": at(minutes=minute)}), c.store.insert("signals", {"turn_id": f"s{n}", "thumb": thumb, "thumb_time": at(minutes=minute)})
    got = {f.claim: f for f in Tracer().run(c)}
    for f in got.values():
        f.validate()
    return got


def test_how_far_an_answer_went():
    flags = ("shared", "scheduled", "artifact", "notified")
    none = traced()["impact"].value
    assert (none["tier"], none["follow_ups"], none["similar_turns"]) == (0, 0, 0) and not any(none[k] for k in flags)
    for field, key in zip(("share", "schedule", "artifact", "notification"), flags):
        got = traced([("t1", {"impact_tier": 1, "follow_ups": 2, field: True}), ("t2", {"impact_tier": 3, "follow_ups": 1}), ("t9", {"impact_tier": 9, "follow_ups": 9})], [("p", "x", None, 0)] * 2)["impact"].value
        assert (got["tier"], got["follow_ups"], got["similar_turns"]) == (3, 3, 2) and [k for k in flags if got[k]] == [key]


def rated(a_up=0, a_down=0, b_up=0, b_down=0):
    out = []
    for team, thumb, n in (("alpha", "up", a_up), ("alpha", "down", a_down), ("beta", "up", b_up), ("beta", "down", b_down)):
        out += [(f"{team}{thumb}{k}", team, thumb, len(out) + k) for k in range(n)]
    return out


def test_teams_that_rate_one_answer_differently():
    split = traced(same=rated(8, 0, 0, 8))["rating_split"]
    assert split.value["follows_team_lines"] and (split.value["teams_up"], split.value["teams_down"], split.value["ratings"], split.value["strength"]) == (["alpha"], ["beta"], 16, "clear") and split.confidence == 0.85
    mixed = traced(same=rated(4, 4, 4, 4))["rating_split"]
    assert not mixed.value["follows_team_lines"] and mixed.confidence == 0.5 and (mixed.value["teams_up"], mixed.value["teams_down"]) == ([], []) and mixed.value["strength"] != "clear"
    small = traced(same=rated(8, 0, 0, 3))["rating_split"].value
    assert small["teams_up"] == ["alpha"] and "beta" not in small["teams_down"] and small["ratings"] == 11
    for same in (rated(8), rated(8, 8), rated(8, 0, 8, 0), [("p", "alpha", "up", 0), ("q", "unknown", "down", 1), ("r", None, "down", 2)], []):
        assert "rating_split" not in traced(same=same)


def test_a_person_has_one_say_the_last():
    same = [*rated(8, 0, 0, 7), ("betadown0", "beta", "down", 90), ("alphaup0", "alpha", "down", 99)]
    assert traced(same=same)["rating_split"].value["ratings"] == 15
    turned = [("p", "alpha", "down", 5), ("p", "alpha", "up", 9), ("q", "beta", "up", 1)]
    assert "rating_split" not in traced(same=turned) and "rating_split" in traced(same=[("p", "alpha", "up", 5), ("p", "alpha", "down", 9), ("q", "beta", "up", 1)])
