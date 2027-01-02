"""When a person is asked, at the edges: how large, how far, how many. Each test takes a board that asks for nobody and changes one thing on it."""
import pytest

from agents.friday import holds
from rules import engine

T, RAW = "main.sales.orders", "main.sales.orders_raw"
WHOLE = {"kind": "window", "quality": "exact", "tables": [T], "expected_source": T}


def wrong(answer=80.0, verified=100.0, **more):
    return ("answer_incorrect", {"answer_value": answer, "verified_value": verified, **more}, 0.9)


def cause(sub="wrong_time_window", experiment="sql_forensics", **more):
    return ("context_cause", {"sub_cause": sub, "asset": T, "experiment": experiment, **more}, 0.9)


def diff(**more):
    return ("sql_diff", {**WHOLE, **more}, 0.9)


def part(name, outcome="different", **more):
    return ("sql_part", {"part": name, "outcome": outcome, **more}, 0.9)


def gap(name, share, value=None):
    return ("gap_part", {"part": name, "share": share, "value": value}, 0.9)


def sick(**more):
    return ("source_unhealthy", {"asset": T, **more}, 0.9)


RIGHT, WELL = ("answer_correct", {"answer_value": 100.0, "verified_value": 100.0}, 0.9), ("source_healthy", {}, 0.9)
PLAIN = (wrong(), cause(), diff(), part("window"))
SPLIT = ("rating_split", {"follows_team_lines": True, "ratings": 6}, 0.9)


def asks(*claims, **about):
    board = [{"agent": "x", "claim": c, "value": v, "confidence": k} for c, v, k in claims]
    return set(holds.reasons(board, engine.decide(board), **about))


def test_a_plain_board_asks_for_nobody():
    assert asks(*PLAIN) == set() and asks(RIGHT, SPLIT) == set()


@pytest.mark.parametrize("name, share, asked", [("filter", 0.05, True), ("filter", -0.05, True), ("filter", 0.049, False), ("filter", -0.049, False), ("filter", None, False), ("window", 0.9, False), ("unexplained", 0.0499, False)])
def test_a_part_of_the_gap_counts_from_one_twentieth_on(name, share, asked):
    assert asks(*PLAIN, gap(name, share)) == ({"compound_cause"} if asked else set())


@pytest.mark.parametrize("share, asked", [(0.05, True), (-0.05, True), (0.049, False), (None, False)])
def test_what_nobody_can_explain_counts_from_one_twentieth_on(share, asked):
    assert asks(*PLAIN, gap("unexplained", share)) == ({"unmodelled_evidence"} if asked else set())
    mended = ("minimal_repair", {"clause": "window", "matches": True, "alternatives": 1}, 0.9)
    assert asks(*PLAIN, gap("unexplained", share), mended) == set(), "the same statement with the right period gives the right figure: that is the explanation"


@pytest.mark.parametrize("sub, name, known", [("wrong_agent", "source", True), ("wrong_metric_definition", "aggregate", True), ("wrong_aggregation", "measure", True), ("lost_context", "window", True), ("lost_context", "filter", True), ("lost_context", "measure", True),
                                              ("wrong_time_window", "source", False), ("wrong_metric_definition", "window", False), ("wrong_agent", "window", False), ("lost_context", "join", False)])
def test_a_cause_may_show_in_another_part_than_its_own_only_where_it_can(sub, name, known):
    assert ("compound_cause" in asks(wrong(), cause(sub), diff(kind="none"), gap(name, 0.5))) is not known


@pytest.mark.parametrize("answer, asked", [(1.0, True), (100.0, False), (1.01, True), (1.02, False), (1.2, False), (10000.0, True), (9000.0, False), (-1.0, True), (0.0, False), (None, False)])
def test_a_figure_a_hundred_times_off_is_a_question_of_units(answer, asked):
    assert asks(wrong(answer, 100.0), *PLAIN[1:]) == ({"ambiguous_number"} if asked else set())
    assert "ambiguous_number" not in asks(wrong(answer, 100.0), cause("wrong_aggregation"), diff(kind="aggregate"), part("aggregate")), "another calculation may give any figure"


def test_a_split_between_teams_is_clear_from_six_ratings_on_unless_its_test_says_otherwise():
    split = lambda **more: ("rating_split", {"follows_team_lines": True, **more}, 0.9)  # noqa: E731
    assert asks(RIGHT, split(ratings=6)) == set() and asks(RIGHT, split(ratings=5)) == asks(RIGHT, split()) == {"unverified_split"}
    assert asks(RIGHT, split(ratings=5, strength="clear")) == set() and asks(RIGHT, split(ratings=60, strength="unclear")) == {"unverified_split"}
    assert asks(split(ratings=6)) == {"unverified_split"}, "nobody checked the figure both teams speak of"


def test_a_second_definition_alone_shows_no_disagreement():
    dual = ("dual_definition", {"definitions": 2}, 0.9)
    assert asks(RIGHT, dual) == {"cause_by_elimination"} and asks(RIGHT, dual, SPLIT) == set()
    follows = lambda default: ("definition_match", {"definition": "b", "matches": True, "is_default": default}, 0.9)  # noqa: E731
    assert asks(RIGHT, dual, follows(False)) == set() and asks(RIGHT, dual, follows(True)) == {"cause_by_elimination"}
    assert asks(*PLAIN, follows(False)) >= {"answer_matches_other_definition"} and "answer_matches_other_definition" not in asks(*PLAIN, follows(True))
    other = (wrong(), cause("wrong_metric_definition"), diff(kind="measure"), part("measure"))
    assert asks(*other) == set() and asks(*other, dual) == {"answer_matches_other_definition"} and "answer_matches_other_definition" not in asks(*other, dual, ("definition_match", {"definition": "b", "matches": False, "is_default": True}, 0.9))


@pytest.mark.parametrize("how, reason", [("window_match", "cause_by_coincidence"), ("ontology_lookup", "cause_by_elimination"), ("access_removed", None)])
def test_a_cause_that_was_guessed_is_looked_at(how, reason):
    board = (wrong(), cause("should_have_asked", how))
    assert asks(*board) == ({reason} if reason else set())


@pytest.mark.parametrize("more, asked", [({}, True), ({"material": "unknown"}, True), ({"material": "no"}, False), ({"asset": RAW}, False), ({"asset": RAW, "depth": 1}, True), ({"asset": RAW, "depth": 0}, False), ({"asset": None}, True), ({"asset": "sales.orders"}, True)])
def test_a_table_nobody_tested_is_asked_about_only_where_it_can_matter(more, asked):
    found = asks(*PLAIN, sick(**more))
    assert ("source_material_unknown" in found) is asked
    if more.get("asset") == RAW and not asked:
        for unread in (diff(quality="partial"), diff(tables=[]), diff(tables=None), diff(tables=["other_value"]), diff(tables=[RAW])):
            assert "source_material_unknown" in asks(wrong(), cause(), unread, part("window"), sick(**more)), unread


def test_data_is_called_wrong_by_itself_only_when_it_is_known_to_have_moved_the_figure():
    assert asks(RIGHT, sick(material="yes")) == set() and asks(RIGHT, sick(material="no")) == {"source_material_unknown"}
    assert "check_conflict" in asks(*PLAIN, sick(material="yes")) and "check_conflict" not in asks(*PLAIN, sick(material="yes", asset=RAW)) and "check_conflict" in asks(*PLAIN, sick(material="yes", asset=RAW, cited="sales.orders"))
    assert "check_conflict" not in asks(*PLAIN, sick(material="no")) and "check_conflict" in asks(wrong(), cause(), diff(expected_source=None), part("window"), sick(material="yes", asset=RAW)), "nobody knows which table the check used"


def test_two_checks_that_do_not_agree_are_looked_at():
    side = lambda s: ("does_not_reconcile", {"side": s}, 0.9)  # noqa: E731
    assert asks(*PLAIN, side("answer")) == set() and asks(*PLAIN, side("verified")) == asks(*PLAIN, side("unknown")) == asks(*PLAIN, side("answer"), side("verified")) == {"check_conflict"}
    assert asks(*PLAIN, ("check_conflict", {"between": "second_route"}, 0.9)) == {"check_conflict"}
    assert asks(RIGHT, WELL, diff(), part("window"), sick(material="yes")) >= {"check_conflict"}, "right, and the statement departs from the route"
    assert "check_conflict" not in asks(RIGHT, WELL, diff(quality="partial"), part("window"), sick(material="yes"))
    same = (wrong(), diff(kind="none"))
    assert "check_conflict" in asks(*same, cause()) and "check_conflict" not in asks(*same, cause("should_have_asked")) and "check_conflict" not in asks(wrong(), diff(kind="none", quality="partial"), cause())


def test_what_was_said_before_matters_only_when_more_than_one_turn_was_used():
    assert asks(*PLAIN, turns_used=1) == set() and asks(*PLAIN, turns_used=2) == {"unmodelled_evidence"} == asks(*PLAIN, turns_used=3)
    resolved = lambda changed: ("resolved_request", {"changed": changed}, 0.9)  # noqa: E731
    assert asks(*PLAIN, resolved(False), turns_used=2) == set() and asks(*PLAIN, resolved(True)) == {"unmodelled_evidence"} == asks(*PLAIN, resolved(True), turns_used=2)
    source = (wrong(), cause("wrong_source"), diff(kind="source"), part("source"))
    assert asks(*source, turns_used=2) == set() == asks(*source, resolved(True)), "a table is not something a person sets in a conversation"


@pytest.mark.parametrize("claim, reason", [
    (("intermittent", {"runs": 3}, 0.9), "intermittent"), (("sceptic_test", {"outcome": "broke"}, 0.9), "sceptic_broke_it"), (("sceptic_test", {"outcome": "survived"}, 0.9), None), (("sceptic_test", {"outcome": "could_not_test"}, 0.9), None),
    (("answer_unverifiable", {"reason": "scale"}, 0.9), "ambiguous_number"), (("answer_unverifiable", {"reason": "ambiguous_number"}, 0.9), "ambiguous_number"), (("answer_unverifiable", {"reason": "no_route"}, 0.9), None),
    (("unit_or_scale_mismatch", {"stated": "missing"}, 0.9), "ambiguous_number"), (("no_single_repair", {"tried": 3}, 0.9), "unmodelled_evidence"), (("no_context_cause", {"observation": "rows"}, 0.5), "unmodelled_evidence"), (("no_context_cause", {"observation": "none"}, 0.5), None),
    (("visibility_scoped", {"asset": T, "affects_measure": "yes"}, 0.9), "visibility_scoped"), (("visibility_scoped", {"asset": T, "affects_measure": "no"}, 0.9), None), (("visibility_unknown", {"assets": [T]}, 0.9), None),
    (part("grain"), "unmodelled_evidence"), (part("rows"), "unmodelled_evidence"), (part("grain", "same"), None)])
def test_one_more_finding_asks_or_does_not(claim, reason):
    assert asks(*PLAIN, claim) == ({reason} if reason else set())


# ---- a second cause ------------------------------------------------------------------------------------
def test_a_doubt_that_is_left_may_hold_a_second_cause():
    doubt = part("filter", "cannot_tell", expected="region")
    assert asks(*PLAIN, doubt) == {"compound_cause"} and asks(*PLAIN, part("filter", "cannot_tell")) == set()
    assert asks(wrong(), cause(experiment="access_removed"), diff(), part("window"), doubt) == set(), "without that table the answer came right"
    assert asks(*PLAIN, doubt, ("minimal_repair", {"clause": "window", "matches": True, "alternatives": 1}, 0.9)) == set()
    assert asks(wrong(), cause("should_have_asked", "access_removed"), diff(kind="unclear"), doubt) == set()
    assert asks(wrong(), cause("should_have_asked", "sql_forensics"), diff(kind="unclear"), part("measure", "cannot_tell", found="gross")) == set()
    assert asks(wrong(), cause(experiment="access_removed"), diff(quality="partial")) == set() and asks(wrong(), cause(), diff(quality="partial")) == {"compound_cause"} and asks(wrong(), cause()) == set()


def test_two_proven_causes_may_go_together_and_a_guess_or_an_unapproved_one_may_not():
    two = (*PLAIN, part("source", found=RAW))
    assert asks(*two) == set() and asks(*two, part("filter", "cannot_tell", expected="region")) == {"compound_cause"}
    assert asks(*two, approved=["wrong_time_window"]) == {"compound_cause"} and asks(*two, approved=["wrong_time_window", "wrong_source"]) == set()
    assert asks(wrong(), cause(experiment="window_match"), diff(kind="source"), part("source", found=RAW)) >= {"compound_cause"}
    assert asks(*PLAIN, ("context_cause", {"sub_cause": "wrong_source", "asset": RAW, "experiment": "deep_dive"}, 0.5)) == {"compound_cause"}


def test_on_another_table_a_column_is_judged_by_its_name():
    other = lambda expected, found, *more: asks(wrong(), cause("wrong_source"), diff(kind="source"), part("source", found=RAW), part("measure", "cannot_tell", **{k: v for k, v in (("expected", expected), ("found", found)) if v}), *more)  # noqa: E731
    assert other("net", "net") == set() and other("net", "gross") == {"compound_cause"} == other(None, "gross")
    for rows in engine.ROW_COUNT:
        assert other("orders", rows, part("aggregate", "same")) == set() and other("orders", rows) == other("orders", rows, part("join", "same")) == other("orders", rows, part("aggregate", "cannot_tell", relation="other")) == {"compound_cause"}
    agent = (wrong(), cause("wrong_agent"), diff(kind="agent"), part("agent", found="x"), part("measure", "cannot_tell", expected="net", found="net"))
    assert asks(*agent) == set()
    assert asks(wrong(), cause("wrong_time_window"), diff(), part("window"), part("measure", "cannot_tell", expected="net", found="net")) == {"compound_cause"}, "on the certified table the same name would have been the same column"


def test_a_label_on_a_table_that_was_taken_away_holds_nothing_more():
    board = lambda relation, how: asks(wrong(), cause("wrong_source", how), diff(kind="source"), part("source", found=RAW), part("window", "cannot_tell", expected="last_month", relation=relation), part("filter"), approved=["wrong_source", "wrong_filter"])  # noqa: E731
    assert board("other", "access_removed") == set() and board("other", "sql_forensics") == board("shifted", "access_removed") == {"compound_cause"}


def test_a_figure_that_is_right_on_bad_data_is_not_settled_while_the_statement_departs():
    sound = (RIGHT, sick(material="yes"))
    assert asks(*sound) == set() and asks(*sound, diff(quality="partial"), part("window")) == {"compound_cause"} and asks(*sound, diff(kind="none"), part("measure", "cannot_tell", found="gross")) == {"compound_cause"}


def test_without_a_verdict_two_causes_are_worth_a_look_and_one_is_not():
    one, two = (cause("wrong_source"),), (cause("wrong_source"), cause("wrong_filter"))
    assert asks(*one) == set() and asks(*two) == {"compound_cause"} == asks(*one, sick(material="yes"))
    assert asks(gap("window", 0.9)) == set(), "a gap says nothing where nothing was decided"


# ---- the answer read a second time -----------------------------------------------------------------------
@pytest.mark.parametrize("text, asked", [("Net revenue was $80.", False), ("Net revenue was $84.", True), ("Net revenue was $80.05.", False), ("", False), (None, False)])
def test_an_answer_that_reads_differently_with_the_metrics_name_is_looked_at(text, asked):
    found = lambda first: asks(first, *PLAIN[1:], turn={"answer": text}, metric="net_revenue")  # noqa: E731
    assert found(wrong(unit="usd")) == ({"ambiguous_number"} if asked else set()) and found(wrong(None, unit="usd")) == set()
    assert found(wrong(unit="usd", routes_agree=1)) == set(), "a check that counted its routes has read the whole question"


MATCH = ("experiment", {"name": "metric_match", "outcome": "supports"}, 0.9)


def test_an_answer_that_is_another_metrics_own_figure_needs_no_other_explanation():
    """Whatever the gap is, and however far apart the two figures are."""
    for sub in ("missing_knowledge", "should_have_asked"):
        far, near = (wrong(1.0), cause(sub, "metric_match"), MATCH), (wrong(1.0), cause(sub, "access_removed"))
        assert "ambiguous_number" not in asks(*far) and "ambiguous_number" in asks(*near)
    assert "ambiguous_number" in asks(wrong(1.0), cause("wrong_source"), MATCH), "a table a hundred times larger is not what another metric means"
    open_ = (diff(kind="measure"), part("window", "cannot_tell", expected="last_month"))
    assert "compound_cause" not in asks(wrong(), cause("missing_knowledge", "metric_match", basis="experiment"), MATCH, *open_) and "compound_cause" in asks(wrong(), cause("missing_knowledge", "metric_match", basis="experiment"), *open_)
    assert "compound_cause" in asks(wrong(), cause("wrong_metric_definition", "metric_match", basis="experiment"), MATCH, *open_)


def test_the_wrong_agent_is_explained_by_the_table_it_reads():
    mended = ("minimal_repair", {"clause": "source", "matches": True, "alternatives": 1}, 0.9)
    left = lambda sub: "unmodelled_evidence" in asks(wrong(), cause(sub), diff(kind="agent"), part("agent", found="x"), gap("unexplained", 0.9), mended)  # noqa: E731
    assert not left("wrong_agent") and left("wrong_time_window")


def test_a_disagreement_settles_the_measure_only_where_teams_split():
    follows, dual = ("definition_match", {"definition": "b", "matches": True, "is_default": False}, 0.9), ("dual_definition", {"definitions": 2}, 0.9)
    board = [{"agent": "x", "claim": c, "value": v, "confidence": k} for c, v, k in (wrong(), follows, diff(kind="measure"), part("measure"))]
    v = {**engine.decide(board), "verdict": "org_disagrees", "sub_cause": None}
    said = lambda *more: "answer_matches_other_definition" in holds.reasons(board + [{"agent": "x", "claim": c, "value": x, "confidence": k} for c, x, k in more], v)  # noqa: E731
    assert said() and not said(SPLIT)
    assert "answer_matches_other_definition" not in asks(wrong(), cause("wrong_source"), diff(kind="source"), part("source"), dual), "the measure is the certified one"
