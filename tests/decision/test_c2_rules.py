"""Which rule set decides, and that nothing half-written ever does."""
import copy
import os

import pytest

from board.schema import SUB_CAUSES
from core.log import set_setting
from fixtures.foundry import harness
from rules import engine

V2 = harness.RULES["v2"]


def _approve(store, rules, version=None):
    set_setting(store, "rules.active", {"version": version or (rules or {}).get("version"), "rules": rules, "previous": {}, "approved_by": "admin@example.invalid"}, "admin@example.invalid")


def test_the_file_decides_until_an_admin_has_approved_another_set(store):
    assert engine.active_rules(store) == engine.load_rules()
    _approve(store, engine.load_rules(V2))
    assert engine.active_rules(store) == engine.load_rules(V2)
    _approve(store, engine.load_rules())
    assert engine.active_rules(store) == engine.load_rules(), "the way back is the same way"


def _broken():
    def change(path, value):
        rules = engine.load_rules(V2)
        *way, last = path
        at = rules
        for k in way:
            at = at[k]
        if value is KeyError:
            del at[last]
        else:
            at[last] = value
        return rules
    first = ("rules", "ai_wrong_failed_turn")
    yield from ({}, [], "2027.01-4", {"version": "9"}, change(("version",), 9), change(("version",), ""), change(("order",), []), change(("order",), KeyError),
                change(("order",), ["ai_wrong", "ai_wrong"]), change(("order",), ["no_such_rule"]), change(("order",), "ai_wrong"), change(first, KeyError), change(first, None),
                change((*first, "verdict"), "guilty"), change((*first, "verdict"), KeyError), change((*first, "sub_cause"), "bad_luck"), change((*first, "needs"), []),
                change((*first, "needs"), "answer_correct"), change((*first, "not"), [1]), change(("always_review",), ["belief_wrong"]), change(("always_review",), KeyError),
                change(("rules", "ai_wrong", "needs"), ["answer_incorect", "context_cause"]), change(("rules", "ai_wrong", "not"), ["visibility_scoped.affect"]), change((*first, "needs_any"), ["no_such_claim"]),
                change(("rules", "ai_wrong", "nott"), ["check_conflict"]), change(("review_if",), ["check_conflit"]), change(("review_if",), ["answer_unverifiable+rating_split.teams"]),
                change(("always_review",), ["unresolved", "belief_worng"]), change(("confidence", "max_bonuss"), 0.08), change(("revew_if",), ["check_conflict"]),
                change(("review_if",), [None]), change(("review_if",), "intermittent"), change(("confidence", "max_bonus"), "0.08"), change(("confidence", "max_bonus"), 8), change(("confidence",), []))


@pytest.mark.parametrize("rules", list(_broken()), ids=str)
def test_a_set_this_engine_cannot_run_leaves_the_file_in_charge(store, rules):
    _approve(store, rules, "2027.01-4")
    assert engine.active_rules(store) == engine.load_rules()


def test_a_stored_set_must_be_the_version_that_was_approved(store):
    _approve(store, engine.load_rules(V2), "2027.01-3")
    assert engine.active_rules(store)["version"] == engine.load_rules()["version"]


def test_rules_are_read_once_and_nobody_can_change_them_for_the_next_reader(store, tmp_path, monkeypatch):
    reads, real = [], engine.yaml.safe_load
    monkeypatch.setattr(engine.yaml, "safe_load", lambda text: reads.append(1) or real(text))
    path = tmp_path / "rules.yaml"
    path.write_text(V2.read_text())
    first = engine.load_rules(path)
    whole = copy.deepcopy(first)
    first["order"].clear()
    first["rules"]["ai_wrong"]["verdict"] = "data_wrong"
    assert engine.load_rules(path) == whole and len(reads) == 1
    path.write_text(V2.read_text().replace("2027.01-4", "2027.02-1"))
    os.utime(path, ns=(1, 1))
    assert engine.load_rules(path)["version"] == "2027.02-1" and len(reads) == 2, "a changed file is read again"
    _approve(store, whole)
    engine.active_rules(store)["order"].clear()
    assert engine.active_rules(store) == whole


def test_the_shipped_rule_sets_can_run_and_name_only_known_causes():
    for path in (None, V2):
        rules = engine.load_rules(path)
        assert engine.valid_rules(rules) and set(rules["rules"]) == set(rules["order"])
        assert {r.get("sub_cause") for r in rules["rules"].values()} <= {None, *SUB_CAUSES}


def test_a_board_holds_no_name_that_a_rule_may_not_ask_for():
    """The closed list of evidence names against what boards really hold: every claim, with values that derive every name."""
    from board.findings import CLAIMS
    from test_c2_policy import EVERY, findings
    values = {"unit_or_scale_mismatch": {"stated": "wrong"}, "definition_match": {"matches": True, "is_default": False}, "visibility_scoped": {"affects_measure": "yes"},
              "context_cause": {"sub_cause": "missing_knowledge", "experiment": "metric_match", "basis": "experiment"}}
    seen = set(engine.board([{"claim": c, "value": values.get(c, {}), "confidence": 0.9} for c in CLAIMS]))
    for b in EVERY[::7]:
        seen |= set(engine.board(findings(b)))
    assert seen <= engine.EVIDENCE and {n for n in seen if "." in n} == set(engine.DERIVED), engine.EVIDENCE ^ seen


def test_rule_set_two_asks_about_a_guess_however_the_guess_was_recorded():
    """The evidence agents say `basis` themselves; a board from before they did is read by its experiment. What the statement proves is no guess."""
    f = lambda c, v, k=0.9: {"agent": "x", "claim": c, "value": v, "confidence": k}  # noqa: E731
    d = lambda *more: engine.decide([f("answer_incorrect", {}), *more], engine.load_rules(V2))  # noqa: E731
    match = f("context_cause", {"sub_cause": "wrong_time_window", "experiment": "window_match"})
    shown = [f("sql_diff", {"kind": "window", "quality": "exact"}), f("sql_part", {"part": "window", "outcome": "different"})]
    assert d(match)["review_reasons"] == ["context_cause.coincidence"] and d(match, *shown)["review_reasons"] == [] and not d(match, *shown)["needs_review"]
    assert d(f("context_cause", {"sub_cause": "missing_knowledge", "experiment": "ontology_lookup"}))["review_reasons"] == ["context_cause.elimination"]


def _board(*claims):
    return engine.board([{"agent": "x", "claim": c, "value": v, "confidence": 0.9} for c, v in claims])


def test_a_measure_nobody_defined_is_the_certified_one_only_where_it_gives_the_figure_to_the_digit():
    unread = [("sql_diff", {"kind": "none", "quality": "exact"}), ("sql_part", {"part": "measure", "outcome": "cannot_tell", "found": "net"})]
    tried = lambda outcome, v: ("experiment", {"name": "clause_repair", "outcome": outcome, "points_to": "missing_knowledge", "subject": "measure", "value": v, "compared_with": 1000.0})  # noqa: E731
    assert engine.undefined(_board(*unread)) and not engine.undefined(_board(*unread, tried("refutes", 1000.0)))
    assert engine.undefined(_board(*unread, tried("refutes", 1015.0))), "near it, within what a check allows, is not it"
    assert engine.undefined(_board(*unread, tried("supports", 1000.0)))


def test_another_metric_brings_its_own_way_of_adding_up_only_where_it_is_shown_to_be_that_metric():
    both = [("sql_diff", {"kind": "measure", "quality": "exact"}), *[("sql_part", {"part": p, "outcome": "different", "expected": "a", "found": "b"}) for p in ("measure", "aggregate")]]
    named = lambda basis: ("context_cause", {"sub_cause": "wrong_metric_definition", "experiment": "sql_forensics", "basis": basis})  # noqa: E731
    two = {"wrong_metric_definition", "wrong_aggregation"}
    assert set(engine.shown_causes(_board(*both))) == two == set(engine.shown_causes(_board(*both, named("coincidence"))))
    assert set(engine.shown_causes(_board(*both, named("experiment")))) == {"wrong_metric_definition"}
    assert set(engine.shown_causes(_board(*both, named("experiment"), ("no_context_cause", {"observation": "aggregate"})))) == two, "the way of adding up is left unexplained"
