"""The smallest group anything is said about: five at least, higher where the file says so, and a question that is gone changes nothing."""
import pytest

from control.people import REV
from core import duties, privacy
from core import log as activity_log
from core.config import LEAST_GROUP, Config


@pytest.mark.parametrize("floor", [0, 1, 4, -5, True, 5.0, 6.5, "5", "many"])
def test_no_file_makes_the_floor_lower_than_five(floor):
    with pytest.raises(ValueError, match="min_group_size"):
        Config.load(overrides={"privacy": {"min_group_size": floor}})


def test_a_line_left_blank_in_the_file_is_the_shipped_number():
    """`min_group_size:` with nothing behind it loaded well, and then every page that asks for the floor failed."""
    assert Config.load(overrides={"privacy": {"min_group_size": None}}).setting("privacy.min_group_size") == privacy.FLOOR


@pytest.mark.parametrize("floor", [5, 6, 50])
def test_it_may_be_higher(floor):
    assert Config.load(overrides={"privacy": {"min_group_size": floor}}).setting("privacy.min_group_size") == floor >= LEAST_GROUP == privacy.FLOOR


@pytest.fixture(scope="module")
def world():
    import conftest
    return conftest.World(investigate=True)


def test_a_higher_floor_holds_for_the_log_too(world):
    """The log was read with the shipped floor, whatever the file said."""
    def shown(floor):
        rows = world.store.select("activity_log", {"action": "verdict.issued"})
        return len(activity_log.visible(world.store, {"email": "gov@example.invalid", "roles": ["governance"], "floor": floor}, rows))
    assert shown(5) > 0 == shown(100_000)


def _gone(store, case):
    """Retention took the questions of this case."""
    store.delete("turns_redacted", {"turn_id": ("in", [*(case["turn_ids"] or []), case["turn_id"]])})


def test_who_complained_may_not_judge_it_once_the_question_is_gone(world):
    """Retention deletes the question. The link by hash stays, so the one who asked still cannot rule on their own complaint."""
    case = next(c for c in world.store.select("cases", order="case_id asc") if world.store.count("turns_redacted", {"turn_id": c["turn_id"]}))
    link = next(n for n in world.store.select("staff_notes", {"subject": case["case_id"], "note_id": ("like", privacy.ASKER + "%")}))
    world.store.update("staff_notes", {"note_id": link["note_id"]}, {"author": privacy.hash_person(REV, world.base)})
    _gone(world.store, case)
    for action in ("case.review", "case.rule", "case.second_look"):
        assert "complaints" in (duties.conflict(world.store, action, case["case_id"], REV, world.base) or ""), action
        assert duties.conflict(world.store, action, case["case_id"], "somebody.else@example.invalid", world.base) is None


def test_one_withheld_case_does_not_empty_the_quality_page(world):
    """A small group's case that nobody labelled took every figure of the night's run off the page, for everybody. What the run
    counted holds nothing of that case. A run that did count one gives the same figures without it."""
    from core import evals, util
    store, cfg = world.store, world.base
    gate = lambda: privacy.Gate(store, {}, 5).closed_cases()  # noqa: E731
    if not gate():
        _gone(store, store.select("cases", {"cause": ("!=", "")}, order="case_id asc", limit=1)[0])
    for n, c in enumerate(c for c in store.select("cases", order="case_id asc") if c["case_id"] not in gate() and store.count("findings", {"case_id": c["case_id"]})):
        store.insert("eval_set", {"item_id": f"evi_floor{n}", "case_id": c["case_id"], "label": c["cause"] or "no_fault", "source": "reviewed", "domain": c["domain"], "frozen_at": util.iso(),
                                  "findings": [{k: f[k] for k in ("agent", "claim", "value", "confidence")} for f in store.select("findings", {"case_id": c["case_id"]})]})
    assert store.count("eval_set") >= evals.MIN_ITEMS
    shown = lambda: privacy.shown_to_all(store.get("eval_runs", evals.run(store, cfg, subject="current", label="night", by="test")["run_id"]))["metrics"]  # noqa: E731
    lonely = next(iter(gate()))
    assert not store.count("eval_set", {"case_id": ("in", list(gate()))})
    assert shown()["n"] == store.count("eval_set")
    store.insert("eval_set", {**store.select("eval_set", limit=1)[0], "item_id": "evi_lonely", "case_id": lonely})
    assert shown()["n"] == store.count("eval_set") - 1


def test_nor_rule_on_the_metric_they_disputed():
    """The ruling on a metric looked only at questions that are still there: after retention the one who complained could settle it."""
    import conftest
    from app.backend import governance
    w = conftest.World(investigate=True)
    case = next(c for c in w.store.select("cases", order="case_id asc") if w.store.count("staff_notes", {"subject": c["case_id"], "note_id": ("like", privacy.ASKER + "%")}))
    w.store.update("cases", {"case_id": case["case_id"]}, {"cause": "org_disagrees", "metric": "floor_metric", "planted": False})
    w.store.update("staff_notes", {"subject": case["case_id"], "note_id": ("like", privacy.ASKER + "%")}, {"author": privacy.hash_person(REV, w.base)})
    _gone(w.store, case)

    def rule(email):
        return governance.rule(w.store, w.store, w.base, {"email": email, "roles": ["governance"]}, "floor_metric", None, "Net of refunds holds.", "Agreed in the council.", None, None)
    with pytest.raises(duties.NotAllowed, match="complaints"):
        rule(REV)
    assert rule("gov.two@example.invalid")["state"] == "waiting"


@pytest.fixture(scope="module")
def few():
    """Twelve verdicts on the labelled set, two of them about a subject one person asked about. Those two were wrong."""
    from behaviour.desk import Board
    from core import util
    b = Board()
    for n in range(6):
        b.add("turns_redacted", domain="many", person_hash=f"p{n}", question="q", time="2026-01-01T00:00:00.000Z")
    for n in range(12):
        wrong = n >= 8
        c = b.add("cases", case_id=f"case_{n}", domain="few" if n >= 10 else "many", state="learn", cause="ai_wrong", sub_cause="wrong_source", turn_id=f"t{n}", turn_ids=[f"t{n}"], planted=False, metric="net_revenue", related_cases=[], assets=[])
        b.add("verdicts", verdict_id=f"v{n}", case_id=c["case_id"], verdict="ai_wrong", sub_cause="wrong_source", rule="r1", confidence=0.8, skipped_review=True, review_outcome="overturned" if wrong else "confirmed", superseded=False, review_reasons=[])
        b.add("eval_set", item_id=f"evi{n}", case_id=c["case_id"], label="data_wrong" if n >= 10 else "ai_wrong:wrong_source", source="reviewed", domain=c["domain"], findings=[
            {"agent": "verifier", "claim": "answer_incorrect", "value": {"answer_value": 1.0, "verified_value": 2.0}, "confidence": 0.95}, {"agent": "diagnoser", "claim": "context_cause", "value": {"sub_cause": "wrong_source", "basis": "experiment"}, "confidence": 0.95}])
    return b


def _shown(b, kind, roles=()):
    from app.backend import agents_view
    view = privacy.Gate(b.store, {"roles": list(roles)}).view()
    return next(p for p in agents_view.learning(view, b.cfg)["proposals"] if p["kind"] == kind)


def test_a_proposal_gives_no_figure_from_which_a_withheld_verdict_follows(few):
    """The evaluation page leaves the cases of small groups out. The same counts stood under each proposal with them in it, so one
    less the other was what had been withheld."""
    from core import learning
    from rules import engine, precedents
    b, store = few, few.store
    assert set(privacy.Gate(store, {}).closed_cases()) == {"case_10", "case_11"}
    assert learning.propose(store, b.cfg) == 2
    learning.propose_rule_set(store, b.cfg, {**engine.load_rules(engine.RULES_PATH.with_name("challenger.yaml")), "version": "another"}, "ann@example.invalid")
    precedents.record_ruling(store, "net_revenue", None, "The gold table.", "gov@example.invalid", "both agreed", seen=privacy.Gate(store, {}).view())
    rule, bar, rules = (_shown(b, k) for k in ("rule_review", "threshold", "rule_set"))
    assert (rule["evidence"], rule["replay"]["cases"], rule["replay"]["overturns_seen"]) == ({"reviewed": 10, "overturned": 2}, 10, 2)
    assert bar["evidence"] == {"escaped_overturns": ["case_8", "case_9"], "looked_at": 10} and bar["replay"]["cases"] == 10 and bar["replay"]["overturns_seen"] == 2
    assert rules["evidence"]["then"]["n"] == rules["evidence"]["now"]["n"] == rules["replay"]["cases"] == 10 and "On 10 labelled cases" in rules["sentence"]
    assert not {"case_10", "case_11"} & {c["case_id"] for c in rules["replay"]["changes"]} and _shown(b, "metric_ruling")["replay"] == {"cases": 10}
    assert {m["payload"]["n"] for m in store.select("messages", {"kind": "learn"})} == {10}
    whole = {p["kind"]: p for p in store.select("proposals")}           # the decision itself rests on every case
    assert whole["rule_review"]["evidence"]["reviewed"] == 12 and whole["rule_set"]["evidence"]["then"]["n"] == 12 and whole["threshold"]["replay"]["overturns_seen"] == 4


def test_who_proposed_a_change_is_kept_beside_the_figures_for_all(few):
    store = few.store
    p = store.select("proposals", {"kind": "rule_review"})[0]
    store.update("proposals", {"proposal_id": p["proposal_id"]}, {"proposed_by": "ann@example.invalid"})
    duties.asked_by_admin(store, p["proposal_id"], {"email": "ann@example.invalid", "roles": ["admin"]})
    assert _shown(few, "rule_review")["evidence"] == {"reviewed": 10, "overturned": 2, "asked_by_admin": True}
