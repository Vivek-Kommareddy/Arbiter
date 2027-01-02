"""The scorecard of the rules, counted again by hand, and what it takes for a change to pass. What the rules say is set by each item."""
import random
from datetime import timedelta

import pytest

from core import evals, stats, util
from core.log import set_setting
from rules import engine
from tests.behaviour.desk import Board
from tests.behaviour.test_learned import ruled


@pytest.fixture(autouse=True)
def said(monkeypatch):
    """An item's one finding says what the rules decide: (verdict, sub-cause, confidence, review). Below the threshold it is reviewed."""
    def decide(findings, rules=None, precedents=(), review_threshold=0.7, **kw):
        v = findings[0]["value"]
        out = {"verdict": v["verdict"], "sub_cause": v.get("sub"), "confidence": v["confidence"], "rule": v.get("rule", "r1"), "needs_review": v["confidence"] < review_threshold}
        if rules and rules.get("version") in v.get("under", {}):
            out |= v["under"][rules["version"]]
        if precedents:
            out |= {"rule": "binding_precedent", "needs_review": False}
        return out
    monkeypatch.setattr(engine, "decide", decide)


def item(i, label, verdict, confidence=0.9, **v):
    return {"item_id": f"i{i}", "case_id": f"c{i}", "label": label, "precedents": [], "findings": [{"value": {"verdict": verdict, "confidence": confidence, **v}}]}


def right(n, start=0, **kw):
    return [item(start + i, "data_wrong", "data_wrong", **kw) for i in range(n)]


def test_every_number_of_the_scorecard():
    items = [item(1, "data_wrong", "data_wrong", 0.95), item(2, "data_wrong", "belief_wrong", 0.85), item(3, "belief_wrong", "data_wrong", 0.45), item(4, "ai_wrong:wrong_source", "ai_wrong", 0.85, sub="wrong_source"), item(5, "ai_wrong:wrong_source", "ai_wrong", 0.75, sub="wrong_filter"),
             item(6, "no_fault", "unresolved", 0.35), item(7, "org_disagrees", "unresolved", 1.0), item(8, "org_disagrees", "org_disagrees", 0.7)]
    m = evals.score(items)
    assert (m["n"], m["accuracy"], m["cause_accuracy"], m["escaped"], m["escaped_rate"], m["review_rate"]) == (8, 0.625, 0.5, 2, 0.25, 0.25) and (m["decided"], m["decided_accuracy"]) == (6, 0.6667)
    assert m["right_ids"] == ["i1", "i4", "i5", "i6", "i8"] and m["escaped_ids"] == ["i2", "i7"] and m["ids"] == [f"i{k}" for k in range(1, 9)] and m["labels"]["i3"] == "belief_wrong"
    assert m["per_verdict"] == {"ai_wrong": {"precision": 1.0, "recall": 1.0, "f1": 1.0, "support": 2}, "belief_wrong": {"precision": 0.0, "recall": 0.0, "f1": 0.0, "support": 1}, "data_wrong": {"precision": 0.5, "recall": 0.5, "f1": 0.5, "support": 2},
                                "org_disagrees": {"precision": 1.0, "recall": 0.5, "f1": 0.667, "support": 2}, "unresolved": {"precision": 0.5, "recall": 1.0, "f1": 0.667, "support": 1}}
    assert m["macro_f1"] == round((1 + 0 + 0.5 + 0.667 + 0.667) / 5, 4) and m["decided_as"]["i5"] == ["ai_wrong:wrong_filter", False] and m["decided_as"]["i3"] == ["data_wrong", True]
    # stated against right, in bins of a tenth: 0.9 and 1.0 share the last
    assert m["calibration_error"] == round((abs(1 - 0.45 - 1) + abs(1 - 1.95) + abs(1 - 1.7) + abs(2 - 1.45) + abs(1 - 0.35)) / 8, 4)
    assert m["accuracy_range"] == [round(x, 4) for x in stats.binom_interval(5, 8)] and m["escaped_upper"] == round(stats.upper(2, 8), 4)
    assert [w["case_id"] for w in m["wrong"]] == ["c2", "c3", "c7"] and m["wrong"][1] == {"case_id": "c3", "label": "belief_wrong", "got": "data_wrong", "confidence": 0.45, "reviewed": True}


def test_nothing_to_score():
    m = evals.score([])
    assert m["n"] == 0 and [m[k] for k in ("accuracy", "cause_accuracy", "escaped_rate", "review_rate", "macro_f1", "calibration_error", "decided_accuracy")] == [None] * 7 and m["accuracy_range"] == [0.0, 1.0] and m["escaped_upper"] == 1.0


def test_what_sends_a_case_to_a_person():
    items = [item(1, "data_wrong", "belief_wrong", 0.9, rule="odd"), item(2, "data_wrong", "ai_wrong", 0.9, sub="wrong_filter"), item(3, "data_wrong", "org_disagrees", 0.9)]
    assert evals.score(items)["escaped"] == 3 and evals.score(items, review_rules=["odd"])["escaped_ids"] == ["i2", "i3"] and evals.score(items, sub_causes=["wrong_source"])["escaped_ids"] == ["i1", "i3"] and evals.score(items, sub_causes=["wrong_filter"])["escaped"] == 3
    assert evals.score(items, threshold=0.91)["escaped"] == 0 and evals.score(items, threshold=0.9)["escaped"] == 3
    low = [item(3, "org_disagrees", "org_disagrees", 0.2), item(4, "org_disagrees", "org_disagrees", 0.2), item(5, "data_wrong", "data_wrong", 0.2)]
    m = evals.score(low, ruling={"applies_to": ["i3", "i5"]})
    assert m["decided_as"] == {"i3": ["org_disagrees", False], "i4": ["org_disagrees", True], "i5": ["data_wrong", True]}, "a ruling on a metric settles its own disputes"


# ---- a change ----------------------------------------------------------------------------------------------------------------
def labelled(b, items):
    b.store.delete("eval_set", {"item_id": ("!=", "")})
    for i in items:
        b.add("eval_set", **i, domain="sales")


def change(b, **kw):
    return evals.run(b.store, b.cfg, "a try", "what_if", **{"threshold": 0.6, **kw})


def test_a_change_needs_enough_labels():
    b = Board()
    enough = stats.needed(b.cfg.threshold("escape_limit", evals.ESCAPE_LIMIT))
    labelled(b, right(enough - 1, confidence=0.65))
    out = change(b)
    assert not out["passed"] and " 1 more label" in out["reasons"][0] and len(out["changes"]) == enough - 1 and out["changes"][0] == {"case_id": "c0", "label": "data_wrong", "now": "data_wrong", "then": "data_wrong", "review_now": True, "review": False, "escapes_now": False, "escapes": False, "right_now": True, "right": True}
    labelled(b, right(enough, confidence=0.65))
    out = change(b)
    assert out["passed"] and len(out["reasons"]) == 1 and b.store.count("eval_runs") == 2 and b.log("eval.run")[-1]["detail"]["passed"] is True and out["baseline"]["review_rate"] == 1.0 and out["metrics"]["review_rate"] == 0
    assert evals.run(b.store, b.cfg, "x", "what_if", threshold=0.6, save=False)["passed"] and b.store.count("eval_runs") == 2


def test_what_can_only_send_more_to_a_person_needs_no_labels():
    b = Board()
    set_setting(b.store, "rules.always_review", ["r5"], "x")
    labelled(b, right(3) + [item(9, "data_wrong", "belief_wrong", 0.75)])
    for kw, free in (({"threshold": 0.8}, True), ({"threshold": None, "review_rules": ["r5", "r1"]}, True), ({"threshold": 0.7}, True), ({"threshold": 0.69}, False), ({"threshold": None, "review_rules": ["r1"]}, False), ({"threshold": 0.8, "review_rules": []}, False), ({"threshold": 0.8, "sub_causes": []}, False), ({"threshold": None, "rules": {"version": "x"}}, False)):
        assert change(b, **kw)["passed"] is free, kw
    out = change(b, threshold=0.95)
    assert out["passed"] and out["reasons"][1].startswith("note: ") and "25%" not in out["reasons"][0] and "100%" in out["reasons"][1], "what it costs is said"
    assert out["candidate"] == {"review_confidence": 0.95, "rules_version": engine.active_rules(b.store).get("version"), "always_review": ["r5"]} and len(change(b, threshold=0.8)["reasons"]) == 2
    labelled(b, right(20) + [item(99, "data_wrong", "data_wrong", 0.75), item(98, "data_wrong", "data_wrong", 0.75), item(97, "data_wrong", "data_wrong", 0.75)])
    assert len(change(b, threshold=0.8)["reasons"]) == 1, "a few more are not worth a note"


def under(n, now, then, label="data_wrong", start=0, confidence=0.9):
    return [item(start + i, label, now, confidence, under={"new": then}) for i in range(n)]


@pytest.mark.parametrize("name, items, told", [
    ("one new escape", under(1, "belief_wrong", {"needs_review": False}, confidence=0.2), ["rise", "1 case(s)"]),
    ("one for another", under(1, "belief_wrong", {"needs_review": False}, confidence=0.2) + under(1, "belief_wrong", {"verdict": "data_wrong"}, start=1), ["1 case(s)"]),
    ("accuracy falls", under(5, "data_wrong", {"verdict": "belief_wrong", "needs_review": True}), ["accuracy falls"]),
    ("many broken in a large set", under(5, "data_wrong", {"verdict": "belief_wrong", "needs_review": True}) + right(300, 1000), ["5 right verdicts"]),
    ("a few broken in a large set", under(4, "data_wrong", {"verdict": "belief_wrong", "needs_review": True}) + right(300, 1000), None),
    ("as many mended", under(5, "data_wrong", {"verdict": "belief_wrong", "needs_review": True}) + under(5, "belief_wrong", {"verdict": "data_wrong"}, start=50) + right(300, 1000), None),
    ("mended", under(5, "belief_wrong", {"verdict": "data_wrong"}), None)])
def test_what_refuses_a_change(name, items, told):
    b = Board()
    labelled(b, items + right(80, 500))
    out = change(b, threshold=None, rules={"version": "new"})
    assert out["passed"] is (told is None) and all(any(t in r for r in out["reasons"]) for t in told or []) and (told is None or len(out["reasons"]) == len(told)), out["reasons"]


# ---- the night -----------------------------------------------------------------------------------------------------------------
def night(b, items):
    labelled(b, items)
    return evals.run(b.later().store, b.cfg, "nightly")


def test_the_first_nights():
    b = Board()
    few = night(b, right(evals.MIN_ITEMS - 1))
    assert not few["passed"] and "1 more label" in few["reasons"][0] and b.store.count("eval_runs") == 0 and b.log("eval.skipped")[0]["detail"] == {"n": 7, "needed": 8}
    first = night(b, right(evals.MIN_ITEMS))
    assert first["passed"] and first["baseline"] is None and b.store.count("eval_runs") == 1 and first["metrics"]["needs_labels"] == stats.needed(0.05) - 8 and any(r.startswith("note: ") for r in first["reasons"])
    many = night(b, right(stats.needed(0.05)))
    assert many["passed"] and len(many["reasons"]) == 1 and "needs_labels" not in many["metrics"]


def test_a_night_is_judged_on_the_cases_an_accepted_run_got_right():
    b = Board()
    assert night(b, right(50))["passed"]
    worse = night(b, [item(0, "data_wrong", "belief_wrong", 0.2)] + right(49, 1))
    assert worse["passed"] and worse["metrics"]["regressed"] == ["i0"], "one of fifty is no regression"
    worse = night(b, [item(i, "data_wrong", "belief_wrong", 0.2) for i in (0, 1)] + right(48, 2))
    assert not worse["passed"] and worse["reasons"][0].startswith("2 of 50") and worse["metrics"]["regressed"] == ["i0", "i1"]
    slips = night(b, [item(0, "data_wrong", "belief_wrong", 0.9)] + right(49, 1))
    assert not slips["passed"] and slips["reasons"][0].startswith("1 wrong verdict")
    relabelled = night(b, [item(0, "belief_wrong", "data_wrong", 0.2)] + right(49, 1))
    assert relabelled["passed"] and relabelled["metrics"]["never_right"] == 1 and relabelled["metrics"]["regressed"] == [] and "1 case(s)" in relabelled["reasons"][0]
    new = night(b, right(50) + [item(70, "data_wrong", "belief_wrong", 0.9)])
    assert new["passed"] and (new["metrics"]["never_right"], new["metrics"]["never_right_skipping_review"]) == (1, 1)


@pytest.mark.parametrize("wrong, of, red", [(2, 10, False), (3, 30, True), (4, 50, False), (5, 50, True), (3, 38, False), (3, 37, True)])
def test_rules_that_people_keep_proving_wrong(wrong, of, red):
    out = night(Board(), [item(900 + i, "data_wrong", "belief_wrong", 0.1) for i in range(wrong)] + right(of - wrong))
    assert out["passed"] is not red and any("need work" in r for r in out["reasons"]) is red


def test_the_bar_is_the_best_accepted_run_of_the_last_thirty():
    b = Board()
    assert evals.baseline(b.store) is None
    runs = [(0.9, 0.0, True, 20), (0.95, 0.1, True, 20), (0.95, 0.05, True, 20), (1.0, 0.0, False, 20), (1.0, 0.0, True, 7)]
    for k, (acc, esc, ok, n) in enumerate(runs):
        b.later().add("eval_runs", subject="current", passed=ok, metrics={"n": n, "accuracy": acc, "escaped_rate": esc, "ids": [f"a{k}", "x"], "right_ids": [f"a{k}"], "escaped_ids": ["x"] if k else [], "labels": {"x": "data_wrong", f"a{k}": "data_wrong"}})
    best = evals.baseline(b.store)
    assert (best["accuracy"], best["escaped_rate"]) == (0.95, 0.0) and best["right_ids"] == ["a2"] and best["was_right"] == {"a0", "a1", "a2"} and best["was_safe"] == {"a0", "a1", "a2", "x"}
    assert evals.baseline(b.store, [{"item_id": "x", "label": "belief_wrong"}])["was_safe"] == set(), "a case that is gone or has another label is another question"
    for _ in range(30):
        b.later().add("eval_runs", subject="current", passed=True, metrics={"n": 20, "accuracy": 0.5, "escaped_rate": 0.2, "ids": [], "right_ids": []})
    assert evals.baseline(b.store)["accuracy"] == 0.5


# ---- the labelled set ---------------------------------------------------------------------------------------------------------------
def test_which_cases_are_frozen():
    b = Board()
    cases = {k: ruled(b, **kw) for k, kw in {"good": {}, "unread": {"who": None, "outcome": None}, "bare": {}, "planted": {}, "open": {}}.items()}
    b.store.update("cases", {"case_id": cases["planted"]["case_id"]}, {"planted": True}), b.store.update("cases", {"case_id": cases["open"]["case_id"]}, {"state": "investigate"})
    for k, c in cases.items():
        if k != "bare":
            b.add("findings", case_id=c["case_id"], agent="verifier", claim="answer_incorrect", value={"x": 1}, confidence=0.9, evidence="not kept")
    assert evals.freeze(b.store, b.cfg) == {"added": 1, "relabelled": 0, "removed": 0, "size": 1}
    it = b.store.select("eval_set")[0]
    assert (it["item_id"], it["label"], it["source"], it["domain"], it["causes"]) == (cases["good"]["case_id"], "ai_wrong:wrong_source", "reviewer", "sales", ["ai_wrong:wrong_source"]) and it["findings"][0]["claim"] == "answer_incorrect" and set(it["findings"][0]) == set(evals.KEPT)
    assert evals.freeze(b.store, b.cfg) == {"added": 0, "relabelled": 0, "removed": 0, "size": 1}
    b.store.update("verdicts", {"case_id": cases["good"]["case_id"]}, {"verdict": "data_wrong", "sub_cause": None, "reviewed_at": util.iso()})
    assert evals.freeze(b.store, b.cfg) == {"added": 0, "relabelled": 1, "removed": 0, "size": 1} and b.store.select("eval_set")[0]["label"] == "data_wrong"
    b.store.update("verdicts", {"case_id": cases["good"]["case_id"]}, {"review_outcome": "overturned"})
    assert evals.freeze(b.store, b.cfg) == {"added": 0, "relabelled": 0, "removed": 1, "size": 0}


def test_a_case_is_asked_again_without_the_ruling_it_led_to():
    """Only a ruling that binds, that stood before the case was decided and was not made from it may help with the case later."""
    b = Board()
    c = ruled(b)
    b.store.update("cases", {"case_id": c["case_id"]}, {"pattern_key": "k"})
    decided = util.iso(util.parse_ts(b.store.select("verdicts", {"case_id": c["case_id"]}, order="created_at desc")[0]["created_at"]))
    before, after = util.iso(util.parse_ts(decided) - timedelta(days=1)), util.iso(util.parse_ts(decided) + timedelta(days=1))
    for name, binding, at, cases in (("earlier", True, before, ["x"]), ("no cases named", True, before, None), ("not binding", False, before, ["x"]), ("later", True, after, ["x"]), ("of that moment", True, decided, ["x"]), ("its own", True, before, ["x", c["case_id"]])):
        b.add("precedents", precedent_id=name, pattern_key="k", scope="pattern", state="active", binding=binding, decided_at=at, cases=cases, decision="d")
    b.add("findings", case_id=c["case_id"], agent="verifier", claim="dual_definition", value={"verdict": "org_disagrees", "confidence": 0.9}, confidence=0.9)
    evals.freeze(b.store, b.cfg)
    assert {p["precedent_id"] for p in b.store.select("eval_set")[0]["precedents"]} == {"earlier", "no cases named"}


def test_an_order_that_does_not_matter():
    rng = random.Random(3)
    items = [item(i, rng.choice(["data_wrong", "belief_wrong"]), rng.choice(["data_wrong", "belief_wrong", "unresolved"]), round(rng.random(), 2)) for i in range(40)]
    a, z = evals.score(items), evals.score(items[::-1])
    assert {k: v for k, v in a.items() if k not in ("wrong", "right_ids", "escaped_ids", "ids", "labels", "decided_as")} == {k: v for k, v in z.items() if k not in ("wrong", "right_ids", "escaped_ids", "ids", "labels", "decided_as")} and len(a["wrong"]) <= 25
