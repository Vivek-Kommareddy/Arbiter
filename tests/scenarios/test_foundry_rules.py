"""What must hold of any rule set, whatever its numbers: doubt lowers, agreement lifts, a guess stays a guess. Invented data only.

Written from the outside, on boards of findings, so that a planted change to the rules or to how evidence is counted is noticed
even where it moves a confidence and not yet a verdict."""
import itertools

import pytest

from core import sqlscan, util
from fixtures.foundry import harness, oracle
from fixtures.foundry.spec import Scenario, plant
from rules import engine, precedents

LIVE, NEXT = engine.load_rules(), engine.load_rules(harness.RULES["v2"])
BOTH = pytest.mark.parametrize("rules", [LIVE, NEXT], ids=["current", "v2"])
WRONG = ("answer_incorrect", {"verified_value": 100.0, "answer_value": 80.0}, 0.9)
CORRECT = ("answer_correct", {"verified_value": 100.0, "answer_value": 100.0}, 0.9)
CAUSE = ("context_cause", {"sub_cause": "wrong_source", "asset": "main.sales.orders_raw", "experiment": "access_removed", "basis": "experiment"}, 0.8)
GUESS = ("context_cause", {"sub_cause": "wrong_metric_definition", "asset": "main.sales.orders", "experiment": "ontology_lookup", "basis": "elimination"}, 0.6)
SICK = ("source_unhealthy", {"asset": "main.sales.orders", "check": "freshness", "material": "yes"}, 0.9)
HEALTHY = ("source_healthy", {"assets": ["main.sales.orders"]}, 0.85)
HIGHER, LOWER = (("stated_expectation", {"direction": d, "expected_value": None}, 0.85) for d in ("higher", "lower"))
SPREADS, ALONE = (("failure_region", {"tested": 8, "failed": k}, 0.85) for k in (6, 0))
SQL = ("sql_diff", {"kind": "source", "expected": "main.sales.orders", "found": "main.sales.orders_raw"}, 0.88)
SPLIT = ("rating_split", {"teams_up": ["one"], "teams_down": ["two"], "ratings": 8, "follows_team_lines": True}, 0.85)


def decide(rules, *findings):
    return engine.decide([{"claim": c, "value": v, "confidence": k} for c, v, k in findings], rules)


@BOTH
@pytest.mark.parametrize("doubt", [SICK, LOWER, ALONE], ids=["bad_table", "expected_the_other_way", "does_not_repeat"])
def test_a_finding_that_disagrees_lowers_the_confidence_or_brings_a_person(rules, doubt):
    before, after = decide(rules, WRONG, CAUSE), decide(rules, WRONG, CAUSE, doubt)
    assert before["verdict"] == "ai_wrong"
    assert after["confidence"] < before["confidence"] or after["needs_review"] or after["contributing"]


@BOTH
@pytest.mark.parametrize("more", [HIGHER, SPREADS, SQL], ids=["expected_the_same_way", "repeats", "sql_agrees"])
def test_a_finding_that_agrees_lifts_it(rules, more):
    assert decide(rules, WRONG, CAUSE, more)["confidence"] > decide(rules, WRONG, CAUSE)["confidence"]


@BOTH
def test_no_amount_of_agreement_turns_a_guess_into_a_settled_case(rules):
    extra = [HIGHER, SPREADS, SQL]
    for k in range(4):
        for some in itertools.combinations(extra, k):
            assert decide(rules, WRONG, GUESS, *some)["needs_review"], [s[0] for s in some]


@BOTH
def test_nobody_is_told_they_are_mistaken_and_nothing_is_given_up_on_without_a_person(rules):
    assert decide(rules, CORRECT, HEALTHY, HIGHER)["verdict"] == "belief_wrong" and decide(rules, CORRECT, HEALTHY, HIGHER)["needs_review"]
    assert decide(rules, HEALTHY)["verdict"] == "unresolved" and decide(rules, HEALTHY)["needs_review"]
    assert decide(rules, CORRECT, SICK, HIGHER)["verdict"] != "belief_wrong"                   # not while the table was bad
    assert decide(rules, CORRECT, HIGHER)["verdict"] != "belief_wrong"                         # nor while nobody could tell
    for board in ([CORRECT, HEALTHY, HIGHER], [HEALTHY]):                                       # however low an admin puts the threshold
        assert engine.decide([{"claim": c, "value": v, "confidence": k} for c, v, k in board], rules, review_threshold=0.05)["needs_review"]


@BOTH
def test_a_verdict_needs_the_check_it_rests_on(rules):
    alone = decide(rules, SICK)
    assert alone["verdict"] != "data_wrong" or alone["needs_review"]                            # nobody checked the answer
    assert decide(rules, WRONG, SPLIT)["verdict"] != "org_disagrees"                            # it is wrong, whoever likes it
    assert decide(rules, WRONG, CAUSE, SICK)["verdict"] == "ai_wrong"
    assert decide(rules, CORRECT, SICK, SPLIT)["verdict"] == "data_wrong"                       # teams that quarrel over a bad table


@BOTH
def test_of_two_causes_the_better_evidenced_one_leads_in_any_order(rules):
    for pair in itertools.permutations([CAUSE, GUESS]):
        assert decide(rules, WRONG, *pair)["sub_cause"] == "wrong_source"


# ---- how ratings are read ---------------------------------------------------------------------------
def _split(change):
    return harness.run(Scenario(raters="split"), change=change)


def test_teams_that_are_divided_inside_themselves_are_not_a_team_split():
    def mixed(data):
        for a in data["annotations"]:
            if a["user"].endswith("-2@example.invalid"):                        # one person of each team thinks otherwise
                a["value"] = "thumbs_up" if a["value"] == "thumbs_down" else "thumbs_down"
        return data
    assert _split(None).said.verdict == "org_disagrees"
    r = _split(mixed)
    assert r.said.verdict != "org_disagrees" or r.said.reviewed


def test_two_ratings_are_not_a_team_split():
    r = _split(lambda data: data | {"annotations": [a for a in data["annotations"] if a["trace_id"] == "t1"] + [a for a in data["annotations"] if a["value"] == "thumbs_up"][:1]})
    assert r.said.verdict != "org_disagrees" or r.said.reviewed


def test_a_table_changed_weeks_before_the_answer_is_not_to_blame():
    def long_ago(store, platform):
        real = platform.asset_health

        def health(asset, as_of=None):
            h = real(asset, as_of)
            h.changed_hours_before = 700.0
            return h
        platform.asset_health = health
    r = harness.run(Scenario(), prepare=long_ago)
    assert r.said.verdict != "data_wrong", "a change a month old explains nothing"


@pytest.mark.parametrize("kind", ["stale:half", "duplicates:half", "measure:neighbour"])
def test_a_case_worked_three_days_later_ends_the_same(kind):
    """By then the table has been put right. The answer is judged against what it could have known."""
    now, later = (harness.run(Scenario(faults=plant(kind), delay=d)) for d in (0, 72))
    assert now.outcome == later.outcome == "right" and now.said == later.said


def test_no_table_is_put_on_trial_when_the_failure_does_not_repeat():
    r = harness.run(Scenario(access="row_filter"), True, keep=True)              # the person may see fewer rows than the service identity
    seen = {f["value"].get("name") for f in r.detail["store"].select("findings", {"claim": "experiment"})}
    r.detail["store"]._db.close()
    assert "identity_differs" in r.claims and "access_removed" not in seen


@pytest.mark.parametrize("how", ["currency", "having"])
def test_a_cause_reached_only_by_elimination_waits_for_a_person(how):
    r = harness.run(Scenario(faults=plant(f"unmodelled:{how}")))
    assert r.said.reviewed, "nothing on the board points at a cause: naming one is a guess"


def test_a_segment_that_is_not_the_one_asked_for_is_seen_in_the_sql():
    sql = "SELECT SUM(amount) FROM main.sales.orders WHERE region = 'south' AND status = 'complete'"
    assert sqlscan.diff(sqlscan.scan(sql), {"source": "main.sales.orders", "measure": "amount", "window": None, "segment": "north"})["kind"] == "segment"


# ---- small readers, and what is remembered ----------------------------------------------------------
@pytest.mark.parametrize("text, value", [("Net result was -4.2 million.", -4.2e6), ("In 2025 it was 12.5 million", 12.5e6), ("It was 3.1 billion", 3.1e9), ("Q3 came to 7,400", 7400.0)])
def test_a_figure_keeps_its_sign_and_size_and_a_year_is_not_a_figure(text, value):
    assert util.extract_number(text) == pytest.approx(value)


def test_a_ruling_that_was_replaced_no_longer_decides(store):
    case = {"case_id": "c1", "pattern_key": "net value", "domain": "sales"}
    old = precedents.record(store, case, {"verdict": "ai_wrong", "sub_cause": "wrong_source"}, "one", binding=True)
    new = precedents.record(store, case, {"verdict": "org_disagrees", "sub_cause": None}, "two", binding=True)
    assert [p["precedent_id"] for p in precedents.for_case(store, case)] == [new] != [old]


def test_the_harness_grades_with_the_same_words_the_rules_use():
    assert {r["verdict"] for r in LIVE["rules"].values()} | {"unresolved"} <= set(oracle.VERDICTS)
