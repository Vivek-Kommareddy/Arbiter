"""The rule engine at its edges: what each rule needs and what stops it, how sure a verdict is, and which causes stand beside it.
The numbers are those the rule file explains in words."""
import itertools

import pytest

from rules import engine

RULES = engine.load_rules()
SUM = RULES["confidence"]
TWO = engine.load_rules(engine.RULES_PATH.with_name("challenger.yaml"))

WRONG = ("answer_incorrect", {"answer_value": 80.0, "verified_value": 100.0}, 0.8)
RIGHT = ("answer_correct", {"answer_value": 100.0, "verified_value": 100.0}, 0.8)
CAUSE = ("context_cause", {"sub_cause": "wrong_time_window", "asset": "a.b.c", "experiment": "window_match"}, 0.8)
SQL = ("sql_diff", {"kind": "window", "quality": "exact"}, 0.8)
SICK = ("source_unhealthy", {"asset": "a.b.c"}, 0.8)
WELL = ("source_healthy", {}, 0.8)
SPLIT = ("rating_split", {"follows_team_lines": True}, 0.8)
DUAL = ("dual_definition", {"definitions": 2}, 0.8)


def says(direction):
    return ("stated_expectation", {"direction": direction}, 0.8)


def region(tested, failed):
    return ("failure_region", {"tested": tested, "failed": failed}, 0.8)


def decide(*claims, **kw):
    return engine.decide([{"agent": "x", "claim": c, "value": v, "confidence": k} for c, v, k in claims], **kw)


def on(*claims):
    return engine.board([{"agent": "x", "claim": c, "value": v, "confidence": k} for c, v, k in claims])


@pytest.mark.parametrize("board, agree, disagree", [
    ((WRONG, CAUSE), 0, 0),
    ((WRONG, CAUSE, says("higher")), 1, 0), ((WRONG, CAUSE, says("lower")), 0, 1), ((WRONG, CAUSE, says("different")), 0, 0), ((WRONG, CAUSE, says("none")), 0, 0),
    ((WRONG, CAUSE, region(4, 2)), 0, 0), ((WRONG, CAUSE, region(4, 0)), 0, 0), ((WRONG, CAUSE, region(0, 0)), 0, 0),
    ((WRONG, CAUSE, region(4, 0), ("identity_differs", {"identity": "x"}, 0.8)), 0, 0),
    ((WRONG, CAUSE, SICK), 0, 1), ((WRONG, CAUSE, SQL), 1, 0), ((WRONG, ("context_cause", {**CAUSE[1], "experiment": "sql_forensics"}, 0.8), SQL), 0, 0),
    ((WRONG, CAUSE, ("sql_diff", {"kind": "none"}, 0.8)), 0, 0), ((WRONG, CAUSE, ("sql_diff", {"kind": "unclear"}, 0.8)), 0, 0),
    ((WRONG, CAUSE, SQL, says("higher")), 2, 0), ((WRONG, CAUSE, SQL, says("higher"), region(4, 1)), 2, 0), ((WRONG, CAUSE, SICK, says("lower")), 0, 2), ((WRONG, CAUSE, SQL, SICK), 1, 1),
    ((RIGHT, SICK), 0, 0), ((RIGHT, SICK, says("lower")), 1, 0), ((RIGHT, SICK, CAUSE), 0, 1), ((RIGHT, SICK, CAUSE, says("lower")), 1, 1),
    ((SPLIT,), 0, 0), ((DUAL,), 0, 0), ((SPLIT, DUAL), 1, 0), ((SPLIT, SICK), 0, 1), ((SPLIT, DUAL, SICK), 1, 1),
    ((RIGHT, WELL, says("lower")), 0, 0), ((RIGHT, WELL, says("lower"), ("rating_split", {"follows_team_lines": False}, 0.8)), 0, 1)])
def test_each_finding_that_agrees_adds_a_little_and_each_that_disagrees_takes_more(board, agree, disagree):
    v = decide(*board)
    assert v["confidence"] == pytest.approx(0.8 + min(SUM["max_bonus"], agree * SUM["corroboration_bonus"]) - disagree * SUM["contradiction_penalty"])
    assert len(v["support"]["against"]) == disagree and len(v["support"]["for"]) >= 1 + agree
    alone = decide(*board, precedents=[{"precedent_id": "p", "verdict": "nothing like it"}])
    backed = decide(*board, precedents=[{"precedent_id": "p", "verdict": v["verdict"]}, {"precedent_id": "q", "verdict": v["verdict"]}])
    assert alone["confidence"] == v["confidence"] and backed["confidence"] == pytest.approx(v["confidence"] + SUM["precedent_bonus"] * (v["confidence"] >= 0.7)), "precedents count once, however many, and never lift a verdict over the bar for a review"
    assert backed["precedents"] == ["p", "q"]


def test_a_verdict_is_as_sure_as_its_weakest_finding_and_never_certain_or_hopeless():
    assert decide((*WRONG[:2], 0.6), (*CAUSE[:2], 0.9))["confidence"] == 0.6 == decide((*WRONG[:2], 0.9), (*CAUSE[:2], 0.6))["confidence"]
    assert decide((*WRONG[:2], 1.0), (*CAUSE[:2], 1.0))["confidence"] == 0.99
    assert decide((*WRONG[:2], 0.1), (*CAUSE[:2], 0.1), SICK, says("lower"))["confidence"] == 0.05


def test_a_person_is_asked_below_the_threshold_and_not_at_it():
    sure = decide(WRONG, CAUSE, review_threshold=0.8)
    assert not sure["needs_review"] and decide(WRONG, CAUSE, review_threshold=0.801)["needs_review"]
    assert not decide((*WRONG[:2], 0.7), CAUSE)["needs_review"] and decide((*WRONG[:2], 0.699), CAUSE)["needs_review"], "seven in ten where nobody says otherwise"
    assert decide(RIGHT, WELL, says("lower"), review_threshold=0.0)["needs_review"], "that a person is wrong is always looked at"
    nothing = decide()
    assert (nothing["verdict"], nothing["sub_cause"], nothing["needs_review"], nothing["rule"], nothing["support"]) == ("unresolved", None, True, "none", {"for": [], "against": []})
    assert nothing["confidence"] < 0.5


def test_the_persons_expectation_speaks_only_where_both_figures_are_known():
    for value in ({"answer_value": 80.0}, {"verified_value": 100.0}, {}):
        assert decide(("answer_incorrect", value, 0.8), CAUSE, says("higher"))["support"] == {"for": ["answer_incorrect", "context_cause"], "against": []}
    higher_truth, lower_truth = (80.0, 100.0), (100.0, 80.0)
    assert decide(("answer_incorrect", {"answer_value": 90.0, "verified_value": 90.0}, 0.8), CAUSE, says("higher"))["support"]["against"] == ["stated_expectation"], "a truth that is no higher"
    for (said, checked), way in itertools.product((higher_truth, lower_truth), ("higher", "lower")):
        v = decide(("answer_incorrect", {"answer_value": said, "verified_value": checked}, 0.8), CAUSE, says(way))
        assert ("stated_expectation" in v["support"]["for"]) == ((checked > said) == (way == "higher")) != ("stated_expectation" in v["support"]["against"])


def test_a_ruling_in_force_settles_the_dispute_the_evidence_shows_and_nothing_else():
    p = {"precedent_id": "p", "binding": True, "state": "active", "verdict": "org_disagrees", "sub_cause": None}
    plain, v = (decide((*DUAL[:2], 0.5), precedents=x) for x in ([], [p]))
    assert (plain["verdict"], plain["needs_review"]) == ("org_disagrees", True) and (v["verdict"], v["rule"], v["confidence"], v["needs_review"]) == ("org_disagrees", "binding_precedent", SUM["binding_precedent"], False)
    for other in ({**p, "binding": False}, {**p, "state": "proposed"}):
        assert decide((*DUAL[:2], 0.5), precedents=[other])["needs_review"]
    for board in ((), (WRONG, CAUSE), (RIGHT, SICK), (DUAL, SICK), (DUAL, ("source_unhealthy", {"asset": "t", "material": "yes"}, 0.8))):       # another cause, or one beside the dispute
        alone, ruled = decide(*board), decide(*board, precedents=[p])
        assert {k: w for k, w in ruled.items() if k != "precedents"} | {"confidence": 0} == {k: w for k, w in alone.items() if k != "precedents"} | {"confidence": 0} and ruled["rule"] != "binding_precedent"


def test_what_speaks_against_a_rule_stops_it():
    assert decide(SPLIT, WRONG)["verdict"] == "unresolved" and decide(RIGHT, WELL, says("lower"), SICK)["verdict"] == "data_wrong"
    assert decide(WRONG, CAUSE, SPLIT, DUAL)["verdict"] == "ai_wrong", "the first rule that holds"
    assert decide(("context_cause", {"sub_cause": "tool_error", "experiment": "status"}, 0.9), RIGHT, SICK)["rule"] == "ai_wrong_failed_turn"


@pytest.mark.parametrize("extra, right", [((), True), ((says("lower"),), False), ((SPLIT,), False), ((DUAL,), False), ((("rating_split", {"follows_team_lines": False}, 0.8),), True), ((says("none"),), True)])
def test_the_rater_is_asked_only_where_the_answer_would_decide(extra, right):
    rows = [{"agent": "x", "claim": c, "value": v, "confidence": k} for c, v, k in (RIGHT, WELL, *extra)]
    assert engine.follow_up_would_decide(rows) is right
    for gone in ("answer_correct", "source_healthy"):
        assert not engine.follow_up_would_decide([r for r in rows if r["claim"] != gone])


# ---- what the board derives ------------------------------------------------------------------------
def test_the_state_of_a_table_is_told_apart():
    table = lambda *m: {n.split(".")[1] for n in on(*(("source_unhealthy", {"asset": "a", **({"material": x} if x else {})}, 0.9) for x in m)) if n.startswith("source_unhealthy.")}  # noqa: E731
    assert table("yes") == {"material", "suspect"} and table("no") == set() and table("unknown") == table(None) == {"suspect", "untested"}
    assert table("no", "yes") == table("yes", "unknown") == {"material", "suspect"}, "one table that moved the figure is enough, wherever it stands"
    assert table("no", "unknown") == {"suspect", "untested"}


def test_the_reach_of_a_policy_is_told_apart():
    policy = lambda m, *more: {n.split(".")[1] for n in on(("visibility_scoped", {"asset": "a", "affects_measure": m}, 0.9), *more) if n.startswith("visibility_scoped.")}  # noqa: E731
    assert policy("yes") == {"limits", "open", "affects"} and policy("no") == set() and policy("unknown") == policy(None) == {"open", "affects"}
    same = lambda d: ("answer_correct", {"difference": d}, 0.9)  # noqa: E731
    assert policy("unknown", same(0.001)) == {"affects"} and policy("unknown", same(0.0011)) == {"open", "affects"} and policy("yes", same(0.0)) == {"limits", "open", "affects"}
    part = lambda of, value: (("answer_incorrect", {"answer_value": of}, 0.9), ("gap_part", {"part": "unexplained", "value": value}, 0.9))  # noqa: E731
    assert policy("unknown", *part(1000.0, 1.0)) == policy("unknown", *part(-1000.0, -1.0)) == {"affects"} and policy("unknown", *part(1000.0, 1.1)) == policy("unknown", *part(1000.0, None)) == policy("unknown", *part(0.0, 0.0)) == {"open", "affects"}
    assert policy("unknown", ("answer_incorrect", {"answer_value": 1000.0}, 0.9), ("gap_part", {"part": "window", "value": 0.0}, 0.9)) == {"open", "affects"}


def test_of_two_causes_the_better_evidenced_stands_and_of_two_equal_ones_the_later():
    one, two = {"sub_cause": "wrong_filter"}, {"sub_cause": "wrong_source"}
    lead = lambda a, b: on(("context_cause", one, a), ("context_cause", two, b))["context_cause"]["sub_cause"]  # noqa: E731
    assert (lead(0.8, 0.7), lead(0.7, 0.8), lead(0.8, 0.8)) == ("wrong_filter", "wrong_source", "wrong_source")
    assert len(on(("context_cause", one, 0.8), ("context_cause", two, 0.7)).lists["context_cause"]) == 2


def test_one_table_under_a_shorter_name_is_the_same_table():
    assert engine.same_table("Main.Sales.Orders", "sales.orders") and engine.same_table("orders", "main.sales.ORDERS") and engine.same_table("x", "X")
    assert not engine.same_table("main.sales.orders", "ales.orders") and not engine.same_table("main.sales.orders", "main.sales") and not engine.same_table("a.orders", "b.orders")


# ---- how a cause was established -----------------------------------------------------------------------
def part(name, outcome="different", **more):
    return ("sql_part", {"part": name, "outcome": outcome, **more}, 0.7)


def causes(*board, **kw):
    v = decide(*board, **kw)
    return {(c["cause"], c["asset"], c["basis"]) for c in v["contributing"]}


def test_every_part_that_departs_shows_its_cause_when_the_statement_was_read_whole():
    lead = ("context_cause", {"sub_cause": "should_have_asked", "experiment": "ambiguity"}, 0.9)
    whole, part_read = ("sql_diff", {"kind": "window", "quality": "exact"}, 0.7), ("sql_diff", {"kind": "window", "quality": "partial"}, 0.7)
    for name, sub in engine.PART_CAUSES.items():
        found = {c[0] for c in causes(WRONG, lead, whole, part(name))}
        assert found == {f"ai_wrong:{sub}"}, name
        assert causes(WRONG, lead, part_read, part(name)) == (set() if name != "agent" else {("ai_wrong:wrong_agent", None, "experiment")}), "what was not read whole accuses nobody, but for the agent, which is no part of the text"
        assert causes(WRONG, lead, whole, part(name, "same")) == causes(WRONG, lead, whole, part(name, "cannot_tell")) == set()
    for name in ("grain", "rows"):
        assert causes(WRONG, lead, whole, part(name)) == set()
    assert causes(WRONG, lead, part("window")) == set(), "no word on how much was read"
    assert causes(WRONG, lead, whole, part("source", found="a.b.raw")) == {("ai_wrong:wrong_source", "a.b.raw", "experiment")}
    assert causes(WRONG, lead, whole, part("source", found="other_value")) == {("ai_wrong:wrong_source", None, "experiment")}
    assert causes(WRONG, lead, whole, part("window", found="last_month")) == {("ai_wrong:wrong_time_window", None, "experiment")}, "only a table or an agent is a thing to name"


def test_one_mistake_that_shows_in_two_places_is_one_cause():
    lead, whole = ("context_cause", {"sub_cause": "should_have_asked", "experiment": "ambiguity"}, 0.9), ("sql_diff", {"kind": "window", "quality": "exact"}, 0.7)
    match = ("experiment", {"name": "metric_match", "outcome": "supports"}, 0.9)
    names = lambda *b: {c[0].split(":")[1] for c in causes(WRONG, lead, whole, *b)}  # noqa: E731
    assert names(part("agent"), part("source")) == {"wrong_agent"}
    assert names(part("aggregate"), part("measure", found="all_rows")) == names(part("aggregate"), part("measure", found="row_count")) == {"wrong_aggregation"}
    assert names(part("aggregate"), part("measure", found="gross")) == {"wrong_aggregation", "wrong_metric_definition"}
    assert names(part("aggregate"), part("measure", found="gross"), match) == {"wrong_metric_definition"}
    assert names(part("measure", found="row_count")) == {"wrong_metric_definition"} and names(part("aggregate"), match) == {"wrong_aggregation"}
    for claim, slot, name in itertools.product(("context_lost", "context_overcarried"), engine.SLOT_PARTS, ("measure", "window", "filter")):
        lost = (claim, {"slot": slot}, 0.7)
        got = names(part(name), lost)
        assert got == {"lost_context"} if engine.SLOT_PARTS[slot] == name else engine.PART_CAUSES[name] in got and got <= {"lost_context", engine.PART_CAUSES[name]}


def test_the_change_that_mends_the_figure_proves_its_cause_unless_a_second_does_too():
    guess = ("context_cause", {"sub_cause": "wrong_time_window", "experiment": "window_match"}, 0.8)
    mends = lambda clause, matches=True, n=1: ("minimal_repair", {"clause": clause, "matches": matches, "alternatives": n}, 0.9)  # noqa: E731
    basis = lambda *b: decide(WRONG, guess, *b)["basis"]  # noqa: E731
    assert basis() == "coincidence" and basis(mends("window")) == basis(mends("window", n=0)) == basis(mends("window", n=None)) == "experiment"
    assert basis(mends("window", n=2)) == basis(mends("window", matches=False)) == basis(mends("filter")) == basis(mends("window"), mends("filter")) == "coincidence"
    assert basis(mends("window"), mends("window")) == "experiment" == basis(mends("window"), mends("filter", matches=False))


@pytest.mark.parametrize("how, basis", [("window_match", "coincidence"), ("metric_match", "coincidence"), ("deep_dive", "coincidence"), ("ontology_lookup", "elimination"), ("ambiguity", "elimination"),
                                        ("access_removed", "experiment"), ("status", "experiment"), ("sql_forensics", "experiment"), (None, None)])
def test_how_a_cause_was_found_says_how_far_it_is_proven(how, basis):
    assert decide(WRONG, ("context_cause", {"sub_cause": "should_have_asked", "experiment": how}, 0.8))["basis"] == basis
    assert decide(WRONG, ("context_cause", {"sub_cause": "should_have_asked", "experiment": how, "basis": "coincidence"}, 0.8))["basis"] == "coincidence", "what the finding says itself comes first"
    asked = decide(WRONG, ("context_cause", {"sub_cause": "should_have_asked", "experiment": how}, 0.8), ("experiment", {"name": "metric_match", "outcome": "supports"}, 0.9))["basis"]
    assert asked == ("experiment" if how == "ambiguity" else basis)


def test_an_undefined_metric_is_proven_only_when_nothing_else_is_left_to_blame():
    twice, once = ("answer_incorrect", {**WRONG[1], "routes_agree": 2}, 0.8), ("answer_incorrect", {**WRONG[1], "routes_agree": 1}, 0.8)
    none, whole, half = ("context_cause", {"sub_cause": "missing_knowledge", "experiment": "ontology_lookup"}, 0.8), ("sql_diff", {"kind": "unclear", "quality": "exact"}, 0.7), ("sql_diff", {"kind": "unclear", "quality": "partial"}, 0.7)
    new, match = part("measure", "cannot_tell", found="gross"), ("experiment", {"name": "metric_match", "outcome": "supports"}, 0.9)
    basis = lambda *b: decide(none, *b)["basis"]  # noqa: E731
    assert basis(twice, whole, new) == "experiment" == basis(once, half, new, match)
    for less in ((once, whole, new), (twice, half, new), (twice, whole), (twice, whole, part("measure", "cannot_tell", expected="net", found="gross")), (twice, whole, new, part("window")), (once, half, new, match, part("window")), (twice, whole, new, part("join", "cannot_tell"))):
        assert basis(*less) == "elimination", less


@pytest.mark.parametrize("row, open_", [
    (part("window", "cannot_tell"), False), (part("window", "cannot_tell", expected="last_month"), True), (part("window", "cannot_tell", expected_start="2026-01-01"), True),
    (part("filter", "cannot_tell", relation="none"), False), (part("filter", "cannot_tell", relation="extra"), True), (part("rows", "cannot_tell"), True), (part("join", "cannot_tell"), True), (part("window", expected="x"), False)])
def test_a_part_is_in_doubt_only_against_what_the_route_says_of_it(row, open_):
    name = row[1]["part"]
    tried = lambda outcome="refutes", of=name, test="clause_repair": ("experiment", {"name": test, "outcome": outcome, "subject": of}, 0.9)  # noqa: E731
    assert set(engine.doubts(on(row))) == ({name} if open_ else set()) == set(engine.doubts(on(row, tried("supports")))) == set(engine.doubts(on(row, tried(of="other")))) == set(engine.doubts(on(row, tried(test="baseline"))))
    assert not engine.doubts(on(row, tried())), "tried both ways, and the figure did not move"


def test_what_stands_beside_the_verdict_is_listed_once():
    raw, stale = "main.a.raw", lambda asset, m="yes": ("source_unhealthy", {"asset": asset, "material": m}, 0.6)
    source = lambda asset, k: ("context_cause", {"sub_cause": "wrong_source", "asset": asset, "experiment": "deep_dive"}, k)  # noqa: E731
    assert causes(WRONG, CAUSE, stale("main.a.t"), stale("a.t"), stale("main.a.u"), stale("main.a.v", "no"), stale("main.a.w", "unknown")) == {("data_wrong", "main.a.t", "experiment"), ("data_wrong", "main.a.u", "experiment")}
    assert causes(WRONG, CAUSE, source(raw, 0.7), source("a.raw", 0.6), source("main.b.raw", 0.5)) == {("ai_wrong:wrong_source", raw, "coincidence"), ("ai_wrong:wrong_source", "main.b.raw", "coincidence")}
    assert causes(WRONG, CAUSE, ("context_cause", {**CAUSE[1], "asset": "x.y.z"}, 0.7)) == set(), "a second wrong period is the same mistake"
    assert causes(WRONG, source(raw, 0.9), source("main.b.raw", 0.5)) == {("ai_wrong:wrong_source", "main.b.raw", "coincidence")}, "a second wrong table stands beside the first"
    assert causes(WRONG, CAUSE, ("unit_or_scale_mismatch", {"stated": "wrong"}, 0.6)) == {("ai_wrong:presentation_error", None, "experiment")} and causes(WRONG, CAUSE, ("unit_or_scale_mismatch", {"stated": "missing"}, 0.6)) == set()
    other = ("definition_match", {"definition": "b", "matches": True, "is_default": False}, 0.6)
    assert causes(WRONG, CAUSE, other) == {("org_disagrees", None, "experiment")}
    assert causes(RIGHT, SICK, SQL, part("window")) == set(), "a right figure has no cause in its statement"
    shown = decide(WRONG, CAUSE, source(raw, 0.7567), SQL, part("source", found=raw))["contributing"]
    assert shown == [{"cause": "ai_wrong:wrong_source", "asset": raw, "basis": "experiment", "confidence": 0.757}], "the statement proves what was only a guess"


def test_a_disagreement_names_no_cause_that_only_says_which_definition_was_followed():
    parts = (SQL, part("measure", found="gross"), part("aggregate"), part("window"))
    board = (("definition_match", {"definition": "b", "matches": True, "is_default": False}, 0.9), WRONG, *parts)
    assert decide(*board, rules=TWO)["verdict"] == "org_disagrees" and {c[0] for c in causes(*board, rules=TWO)} == {"ai_wrong:wrong_time_window"}
    assert {c[0].split(":")[-1] for c in causes(CAUSE, *board)} == {"wrong_metric_definition", "wrong_aggregation", "org_disagrees"}


def test_a_rule_set_that_asks_for_a_person_says_why():
    guess = ("context_cause", {"sub_cause": "missing_knowledge", "experiment": "ontology_lookup"}, 0.9)
    v = decide(WRONG, guess, rules=TWO, review_threshold=0.1)
    assert v["needs_review"] and v["review_reasons"] == ["context_cause.elimination"] and not decide(WRONG, guess, review_threshold=0.1)["needs_review"]
    both = (SPLIT, ("answer_unverifiable", {"reason": "no_route"}, 0.9))
    assert "answer_unverifiable+rating_split.team_lines" in decide(*both, rules=TWO)["review_reasons"] and not any("+" in r for r in decide(SPLIT, rules=TWO)["review_reasons"])
    failed = decide(("unit_or_scale_mismatch", {"stated": "wrong"}, 0.8), RIGHT, rules=TWO)
    assert (failed["verdict"], failed["sub_cause"]) == ("ai_wrong", "presentation_error"), "a rule may name the cause itself"
    assert decide(RIGHT, SICK, CAUSE)["sub_cause"] is None, "only an error of the AI has a sub-cause"


# ---- which rule set may decide --------------------------------------------------------------------------
def test_a_bonus_may_be_nothing_or_all_and_no_more():
    with_ = lambda **c: engine.valid_rules({**engine.load_rules(), "confidence": {**SUM, **c}})  # noqa: E731
    assert with_(max_bonus=0) and with_(max_bonus=1) and with_(max_bonus=1.0) and not with_(max_bonus=1.01) and not with_(max_bonus=-0.01) and not with_(max_bonus=True)
    assert engine.valid_rules({k: v for k, v in RULES.items() if k != "confidence"}), "the numbers have fallbacks"
    for name in engine.SHAPE:
        assert engine.valid_rules({**RULES, "x": 1}) is False and (engine.valid_rules({k: v for k, v in RULES.items() if k != name}) is (name in ("confidence", "review_if"))), name


def test_rules_without_numbers_fall_back_on_those_of_the_file():
    bare = {k: v for k, v in RULES.items() if k != "confidence"}
    for board in ((WRONG, CAUSE, SQL), (WRONG, CAUSE, SQL, says("higher"), region(4, 1)), (WRONG, CAUSE, SICK)):
        same = [{"precedent_id": "p", "verdict": "ai_wrong"}]
        assert decide(*board, rules=bare, precedents=same)["confidence"] == decide(*board, precedents=same)["confidence"]
    binding = [{"precedent_id": "p", "binding": True, "state": "active", "verdict": "data_wrong"}]
    assert decide(rules=bare, precedents=binding)["confidence"] == decide(precedents=binding)["confidence"]


def test_what_a_caller_changes_in_a_rule_set_stays_with_the_caller(store):
    from core.log import set_setting
    engine.load_rules()["rules"].clear()
    assert engine.load_rules() == RULES
    set_setting(store, "rules.active", {"version": TWO["version"], "rules": TWO}, "admin@example.invalid")
    engine.active_rules(store)["rules"].clear()
    assert engine.active_rules(store) == TWO


def test_a_cause_shown_by_two_certified_queries_stands_without_a_check():
    shown = ("context_cause", {"sub_cause": "wrong_metric_definition", "experiment": "metric_match", "basis": "experiment"}, 0.8)
    assert decide(shown, rules=TWO)["rule"] == "ai_wrong_unchecked" and decide(shown)["verdict"] == "unresolved"
    for less in ({"basis": "coincidence"}, {"experiment": "window_match"}):
        assert decide(("context_cause", {**shown[1], **less}, 0.8), rules=TWO)["verdict"] == "unresolved"
    assert decide(shown, RIGHT, rules=TWO)["verdict"] == "unresolved"


def test_a_board_with_the_headline_alone_still_names_the_part():
    for kind, part_ in {"window": "window", "segment": "filter", "missing_filter": "filter", "fan_out": "join", "partial_rows": "rows", "source": "source"}.items():
        assert set(engine.departures(on(("sql_diff", {"kind": kind, "quality": "exact"}, 0.8)))) == {part_}, kind
        assert set(engine.departures(on(("sql_diff", {"kind": kind, "quality": "exact"}, 0.8), part("measure")))) == {"measure"}, "the parts, where there are any, say it better"


def test_a_match_with_another_metric_is_a_test_of_that_name_that_held():
    tried = lambda name, outcome: engine.metric_matched(on(("experiment", {"name": name, "outcome": outcome}, 0.9)))  # noqa: E731
    assert tried("metric_match", "supports") and not tried("metric_match", "refutes") and not tried("window_match", "supports")
    assert not engine.undefined(on(part("window", "cannot_tell"))) and not engine.undefined(on(part("measure"))) and engine.undefined(on(part("measure", "cannot_tell")))


def test_two_tables_are_told_apart_only_when_both_are_named():
    sick = lambda asset, k: ("source_unhealthy", {"material": "yes", **({"asset": asset} if asset else {})}, k)  # noqa: E731
    assert causes(WRONG, CAUSE, sick("a.b.c", 0.6), sick(None, 0.5)) == {("data_wrong", "a.b.c", "experiment")} and causes(WRONG, CAUSE, sick(None, 0.6), sick("a.b.c", 0.5)) == {("data_wrong", None, "experiment")}


def test_a_cause_the_statement_shows_is_proven_even_for_a_second_table():
    """Two tables are blamed, one by a guess and one by the statement: the statement speaks for its own."""
    guess = ("context_cause", {"sub_cause": "wrong_source", "asset": "main.a.raw", "experiment": "deep_dive"}, 0.5)
    unit = ("context_cause", {"sub_cause": "presentation_error", "experiment": "deep_dive"}, 0.5)
    assert causes(WRONG, CAUSE, unit) == {("ai_wrong:presentation_error", None, "coincidence")} and causes(WRONG, CAUSE, unit, ("unit_or_scale_mismatch", {"stated": "wrong"}, 0.9)) == {("ai_wrong:presentation_error", None, "experiment")}
    assert causes(WRONG, CAUSE, guess, ("sql_diff", {"kind": "window", "quality": "partial"}, 0.7), part("source", found="main.a.raw")) == {("ai_wrong:wrong_source", "main.a.raw", "coincidence")}
