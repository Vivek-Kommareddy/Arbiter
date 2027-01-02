"""What must hold of any rule set, whatever its numbers: doubt lowers, agreement lifts, a guess stays a guess. Invented data only.

Written from the outside, on boards of findings, so that a planted change to the rules or to how evidence is counted is noticed
even where it moves a confidence and not yet a verdict."""
import itertools
from datetime import timedelta

import pytest

from agents.base import Ctx
from core import fixes, learning, sqldiff, sqlshape, util
from core.config import effective
from core.platform import Answer, CertifiedRoute
from fixtures.foundry import harness, oracle
from fixtures.foundry.plan import Intent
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
@pytest.mark.parametrize("doubt", [SICK, LOWER], ids=["bad_table", "expected_the_other_way"])
def test_a_finding_that_disagrees_lowers_the_confidence_or_brings_a_person(rules, doubt):
    before, after = decide(rules, WRONG, CAUSE), decide(rules, WRONG, CAUSE, doubt)
    assert before["verdict"] == "ai_wrong"
    assert after["confidence"] < before["confidence"] or after["needs_review"] or after["contributing"]


@BOTH
@pytest.mark.parametrize("more", [HIGHER, SQL], ids=["expected_the_same_way", "sql_agrees"])
def test_a_finding_that_agrees_lifts_it(rules, more):
    assert decide(rules, WRONG, CAUSE, more)["confidence"] > decide(rules, WRONG, CAUSE)["confidence"]


@BOTH
def test_how_far_a_fault_reaches_says_nothing_about_the_verdict(rules):
    """It is asked after the verdict, and must not move one that is decided again."""
    assert decide(rules, WRONG, CAUSE) == decide(rules, WRONG, CAUSE, SPREADS) == decide(rules, WRONG, CAUSE, ALONE)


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
    """Four people of each team have rated: with three against three, chance is not ruled out (p = 0.1)."""
    def fourth(data):
        for rows, own in ((data["traces"], "conversation_id"), (data["annotations"], "annotation_id")):
            rows += [{**r, "trace_id": r["trace_id"] + "x", own: r[own] + "x", "user": r["user"].replace("-3@", "-4@")} for r in rows if r["trace_id"] in ("r2", "r5")]
        return change(data) if change else data
    return harness.run(Scenario(raters="split"), change=fourth)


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


def test_every_table_the_answer_cites_is_looked_at():
    """The first one is sound. The second stopped loading: whether that matters is for the rules, but it has to be on the board."""
    r = harness.run(Scenario(decoy="stale_unrelated"), keep=True)
    st = r.detail["store"]
    cited, seen = st.get("turns", "t1")["cited_assets"], [f["value"] for f in st.select("findings") if f["claim"] in ("source_unhealthy", "source_healthy", "source_unknown") or f["claim"] == "experiment" and f["value"]["name"] == "source_health"]
    st._db.close()
    assert len(cited) == 2 and cited[1] in {v.get("asset") for v in seen} | {a for v in seen for a in v.get("assets") or []} | {v.get("subject") for v in seen}


@pytest.mark.parametrize("kind, why", [("stale:half", ()), ("duplicates:half", ("source_material_unknown",)), ("measure:neighbour", ())])
def test_a_case_worked_three_days_later_ends_the_same(kind, why):
    """By then the table has been put right. The answer is judged against what it could have known."""
    now, later = (harness.run(Scenario(faults=plant(kind), delay=d)) for d in (0, 72))
    assert now.outcome == later.outcome == ("asked" if why else "right") and now.said == later.said and now.reasons == why      # a load that moved the figure may be a correction: a person says which


@pytest.mark.parametrize("change", ["corrected_up", "corrected_down"])
@pytest.mark.parametrize("rules", ["current", "approved"])
def test_a_figure_the_owner_corrected_is_never_called_wrong_data_unseen(change, rules):
    r = harness.run(Scenario(change=change), rules=rules, keep=True)
    st = r.detail["store"]
    sick = [f["value"] for f in st.select("findings", {"claim": "source_unhealthy"})]
    st._db.close()
    assert r.said.reviewed and "source_material_unknown" in r.reasons
    assert len(sick) == 1 and sick[0]["material"] == "unknown" and (sick[0]["figure_before"] < sick[0]["figure_after"]) is (change == "corrected_up")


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
    found = {asked: sqldiff.headline(sqldiff.compare(sqlshape.read(sql, util.now(), "UTC", 1), CertifiedRoute("main.sales.orders", "amount", "sum", segment=asked, filters={"status": "complete"}))) for asked in ("north", "south")}
    assert found["north"] == "segment" and found["south"] not in ("segment", "extra_filter", "missing_filter")


# ---- small readers, and what is remembered ----------------------------------------------------------
@pytest.mark.parametrize("text, value", [("Net result was -4.2 million.", -4.2e6), ("In 2025 it was 12.5 million", 12.5e6), ("It was 3.1 billion", 3.1e9), ("Q3 came to 7,400", 7400.0)])
def test_a_figure_keeps_its_sign_and_size_and_a_year_is_not_a_figure(text, value):
    assert util.extract_number(text) == pytest.approx(value)


def test_a_ruling_that_was_replaced_no_longer_decides(store):
    case = {"case_id": "c1", "pattern_key": "net value", "domain": "sales"}
    old = precedents.record(store, case, {"verdict": "ai_wrong", "sub_cause": "wrong_source"}, "one")
    new = precedents.record(store, case, {"verdict": "org_disagrees", "sub_cause": None}, "two")
    assert [p["precedent_id"] for p in precedents.for_case(store, case)] == [new] != [old]


def test_the_harness_grades_with_the_same_words_the_rules_use():
    assert {r["verdict"] for r in LIVE["rules"].values()} | {"unresolved"} <= set(oracle.VERDICTS)


@pytest.mark.parametrize("outcome, teaches", [("confirmed", True), ("overturned", False), ("closed_no_action", False), (None, False)])
def test_only_a_verdict_that_a_person_confirmed_is_learned_as_the_truth(store, outcome, teaches):
    store.insert("cases", {"case_id": "c1", "state": "learn"})
    store.insert("verdicts", {"verdict_id": "v1", "case_id": "c1", "verdict": "ai_wrong", "sub_cause": "wrong_source", "reviewer": "reviewer-1@example.invalid", "review_outcome": outcome, "superseded": False})
    assert (learning.truth_for(store, store.get("cases", "c1")) is not None) == teaches


@pytest.mark.parametrize("breaks", [False, True])
def test_a_fix_that_breaks_a_question_that_worked_fails_its_proof(breaks):
    """The draft puts the complaint and the questions like it right each time. What differs is one other question, which was answered rightly before."""
    s = Scenario(faults=plant("measure:neighbour"))
    r = harness.run(s, True, keep=True)
    st, p = r.detail["store"], r.detail["platform"]
    try:
        util.set_clock(p.at + timedelta(hours=1))
        other = Intent("row_count", s.window)
        beside, right = p.issue(other), {p.text: p.figure(p.plan(p.intent), None), p.issue(other): p.figure(p.plan(other), None)}
        st.insert("benchmark", {"benchmark_id": "b1", "question": beside, "pattern_key": "kept", "verified_value": right[beside], "assets": [], "state": "active", "created_at": util.iso()})
        real = p.ask

        def ask(question, identity=None, candidate_fix=None):
            if not candidate_fix:
                return real(question, identity)
            v = (right[question] if question in right else p.verify(question).value) * (3 if breaks and question == beside else 1)
            return Answer(f"{v:,.2f}", v)
        p.ask = ask
        case = next(c for c in st.select("cases") if c["turn_id"] == "t1")
        fix = next(f for f in st.select("fixes", {"case_id": case["case_id"]}) if f["type"] not in ("reply", "recall_notice", "follow_up"))
        proof = fixes.prove(Ctx(st, effective(harness.base(), st), p, case), fix, {"sub_cause": "wrong_metric_definition"})
        assert proof["improved"] and proof["benchmark"]["regressions"] == int(breaks)
        assert proof["status"] == ("failed" if breaks else "passed")
    finally:
        util.set_clock(None)
        st._db.close()
