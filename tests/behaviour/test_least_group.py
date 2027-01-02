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
