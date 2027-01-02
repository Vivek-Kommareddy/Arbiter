"""What the Steward writes down for somebody to do: who gets it, which part of an answer it changes and to what, what it may say went
wrong, and what an approver is warned of. Figures, tables and names are looked for; the sentences around them are not."""
import pytest

from agents.steward import agent as steward
from core import truth, util
from core.platform import Definition, QuestionContext
from tests.investigators.b1_desk import TABLE, desk, route

KNOWN = QuestionContext("net_revenue", "sales", "sales_team", source=TABLE, window="last_month")
OTHER = "main.sales.orders_copy"


def made(verdict="ai_wrong", sub=None, *, findings=(), contributing=(), only=False, known=KNOWN, path=route(), defs=(), case=None, **kw):
    """The drafts for one verdict, by type."""
    c = desk(findings=findings, known=known, path=path, defs=list(defs), case={"domain": "sales", "opened_at": "2026-04-15T10:00:00Z", **(case or {})}, **kw)
    rows = steward.draft(c, {"verdict": verdict, "sub_cause": sub, "contributing": [dict(x) for x in contributing], "confidence": 0.9}, only)
    made.ctx = c
    return rows


def one(*a, **kw):
    """The one draft beside the reply."""
    rows = [r for r in made(*a, **kw) if r["type"] not in ("reply", "explanation")]
    assert len(rows) == 1, rows
    return rows[0]


WRONG = ("verifier", "answer_incorrect", {"answer_value": 1500.0, "verified_value": 1000.0, "route": "sim"})
WHERE = lambda sub, asset=None: ("diagnoser", "context_cause", {"sub_cause": sub, **({"asset": asset} if asset else {})})  # noqa: E731
SICK = lambda asset=TABLE, **kw: ("lineage", "source_unhealthy", {"asset": asset, "check": "freshness", "material": "yes", **kw})  # noqa: E731


# ---- one draft for each cause -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("sub", steward.FIX_FOR)
def test_who_gets_what(sub):
    # the answer went somewhere else than it should: one that came from the right place already needs no page to say so
    row = one(sub=sub, cited=(OTHER,), findings=[WRONG, *([WHERE(sub, "agent:other")] if sub == "wrong_agent" else [])])
    ftype, target, title = steward.FIX_FOR[sub]
    assert row["type"] == ftype and row["cause"] == sub and row["state"] == "drafted" and row["created_at"] and (row["target"] == target or sub == "access_gap") and "What was net revenue last month?" in row["draft"] and row["fix_id"] in [f["fix_id"] for f in made.ctx.store.select("fixes")]
    log = made.ctx.store.select("activity_log", {"action": "steward.drafted"})[0]["detail"]
    assert log["types"] == [ftype, "reply"] and log["causes"] == [sub]


@pytest.mark.parametrize("sub, to", {"wrong_source": TABLE, "wrong_metric_definition": "net_revenue", "missing_knowledge": "net_revenue", "wrong_time_window": "last_month", "wrong_agent": "agent:sales", "should_have_asked": "ask_first", "wrong_join_grain": "one_row_per_key", "wrong_filter": "certified",
                                     "wrong_aggregation": "sum", "presentation_error": "as_measured", "lost_context": "keep"}.items())
def test_the_change_as_fields(sub, to):
    patch = one(sub=sub, cited=(OTHER,), findings=[WHERE(sub, "agent:other" if sub == "wrong_agent" else OTHER)])["patch"]
    assert patch == {"part": steward.PATCH_FOR[sub], "to": to, "metric": "net_revenue", **({"window": "last_month"} if sub == "wrong_time_window" else {})}


@pytest.mark.parametrize("sub", ["wrong_source", "wrong_agent", "wrong_aggregation"])
def test_what_is_right_is_looked_up_or_left_open(sub):
    """From the route, else from the certified definition, else nowhere: a patch that guesses would be followed."""
    d = lambda k, default: Definition(f"d{k}", f"s.t{k}", "m", "avg", "agent:owner", default)  # noqa: E731
    bare = QuestionContext("net_revenue", "sales", "sales_team", window="last_month")
    part = steward.PATCH_FOR[sub]
    got = lambda defs: one(sub=sub, known=bare, path=None, defs=defs, cited=(OTHER,))["patch"]  # noqa: E731
    want = lambda k: {"source": f"s.t{k}", "aggregate": "avg"}.get(part)  # noqa: E731
    for defs, k in (([d(1, False), d(2, True)], 2), ([d(1, False)], 1)):
        p = got(defs)
        assert (p or {}).get("to") == want(k)
    assert got([d(1, False), d(2, False)]) is None and got([]) is None and one(sub="wrong_source", known=QuestionContext(None), path=route())["patch"] is None
    assert one(sub=sub, known=QuestionContext(None), path=None)["draft"] != one(sub=sub, known=KNOWN)["draft"]


def test_no_fix_for_tools_and_access():
    assert one(sub="tool_error")["patch"] is None and one(sub="access_gap")["patch"] is None


# ---- what it says went wrong ---------------------------------------------------------------------------------------------------------
def test_the_table_an_answer_went_to():
    """What the evidence names first, then what the statement read, then what the answer cites. What is right is never named as wrong."""
    draft = lambda **kw: one(sub="wrong_source", **kw)  # noqa: E731
    PART = ("forensic", "sql_part", {"part": "source", "outcome": "different", "found": "main.sales.raw"})
    got = draft(findings=[WHERE("wrong_source", OTHER), PART], cited=(TABLE,))
    assert OTHER in got["draft"] and "raw" not in got["draft"] and got["patch"]["to"] == TABLE
    assert "main.sales.raw" in draft(findings=[PART], cited=("x.y.z",))["draft"] and "x.y.z" in draft(cited=("x.y.z", "agent:a"))["draft"] and "agent:a" not in draft(cited=("x.y.z", "agent:a"))["draft"]
    two = draft(cited=("x.y.z", TABLE, "x.y.w"))["draft"]
    assert "`x.y.z` and `x.y.w`" in two
    already = draft(cited=(TABLE.upper(),))
    assert already["patch"] is None and already["draft"] != got["draft"]
    nothing = draft(cited=())
    assert nothing["patch"]["to"] == TABLE and nothing["draft"].count("`") == 2
    assert "raw" not in draft(findings=[("forensic", "sql_part", {**PART[2], "outcome": "same"})], cited=())["draft"] and "other_value" not in draft(findings=[("forensic", "sql_part", {**PART[2], "found": "other_value"})], cited=())["draft"]


def test_the_agent_an_answer_went_to():
    draft = lambda **kw: one(sub="wrong_agent", **kw)  # noqa: E731
    got = draft(findings=[WHERE("wrong_agent", "agent:hr")])
    assert "agent:hr" in got["draft"] and got["patch"]["to"] == "agent:sales" and "agent:sales" in got["draft"]
    already = draft()
    assert already["patch"] is None, "the turn was answered by agent:sales itself"


def test_figures_are_repeated_only_where_everybody_may_see_them():
    plain, held = one(sub="wrong_filter", findings=[WRONG]), one(sub="wrong_filter", findings=[WRONG, ("access_steward", "visibility_scoped", {"policies": 1, "kinds": ["row_filter"]})])
    assert "1,500" in plain["draft"] and "1,000" in plain["draft"] and "1,500" in held["draft"] and "1,000" not in held["draft"]
    half = one(sub="wrong_filter", findings=[("verifier", "answer_incorrect", {"verified_value": 1000.0})])
    assert "1,000" in half["draft"] and "1,500" not in half["draft"] and "1,000" not in one(sub="wrong_filter")["draft"]


def test_how_far_the_failure_reaches():
    region = lambda **kw: one(sub="wrong_filter", findings=[("hunter", "failure_region", {"tested": 9, "failed": 4, **kw})])["draft"]  # noqa: E731
    assert "4 of 9" in region() and "0 of 9" in region(failed=0) and " of " not in region(tested=0).split("\n\n")[-1] and "4 of 9" not in one(sub="wrong_filter")["draft"]


# ---- tables that were not right ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("check", ["freshness", "quality", "changed_just_before", "partial_load", "schema_change", "null_spike", "duplicate_keys", "anything else"])
def test_what_was_wrong_with_a_table(check):
    row = one("data_wrong", findings=[SICK(check=check, age_hours=30.0), WRONG])
    assert row["type"] == "data_incident" and TABLE in row["title"] and "sales_team" in row["target"] and ("30" in row["draft"]) is (check in ("freshness", "changed_just_before")) and "1,500" in row["draft"] and "1,000" not in row["draft"] and row["patch"] is None
    said = {c: one("data_wrong", findings=[SICK(check=c)])["draft"] for c in ("freshness", "quality", "changed_just_before", "partial_load", "schema_change", "null_spike", "duplicate_keys", "x")}
    assert len(set(said.values())) == 8


def test_each_table_has_an_owner_who_must_hear_of_it():
    rows = made("data_wrong", findings=[SICK(), SICK("main.x.b"), SICK("main.x.c", material="no"), SICK()], contributing=[{"cause": "data_wrong", "asset": "main.x.d"}, {"cause": "data_wrong", "asset": None}])
    incidents = [r for r in rows if r["type"] == "data_incident"]
    assert [r["title"].split(": ")[1] for r in incidents] == [TABLE, "main.x.b", "main.x.d"] and [("sales_team" in r["target"]) for r in incidents] == [True, False, False]


@pytest.mark.parametrize("cited, named", [((TABLE,), TABLE), ((TABLE, "agent:a"), TABLE), ((TABLE, OTHER), None), ((), None)])
def test_a_table_nobody_named(cited, named):
    row = one("data_wrong", cited=cited)
    assert (named in row["title"]) if named else (TABLE not in row["title"] and all(t in row["draft"] for t in cited))


def test_the_impact_goes_into_an_incident():
    row = one("data_wrong", findings=[SICK(), ("tracer", "impact", {"tier": 2, "similar_turns": 7})])
    assert "2" in row["draft"] and "7" in row["draft"] and "case1" in row["draft"] and "7" in one(sub="tool_error", findings=[("tracer", "impact", {"tier": 2, "similar_turns": 7})])["draft"]


def test_who_is_asked_for_access():
    row = one(sub="access_gap", findings=[WHERE("access_gap", OTHER)])
    assert OTHER in row["title"] and OTHER in row["target"] and "sales_team" in row["target"] and OTHER in row["draft"]
    two = [r for r in made(sub="access_gap", findings=[WHERE("access_gap", OTHER), WHERE("access_gap", "x.y")]) if r["type"] == "access_request"]
    assert [OTHER in two[0]["title"], "x.y" in two[1]["title"]] == [True, True] and len(two) == 2


# ---- who is written to ---------------------------------------------------------------------------------------------------------------------
def test_every_cause_gets_its_own_draft():
    rows = made(sub="wrong_source", contributing=[{"cause": "ai_wrong:wrong_filter"}, {"cause": "data_wrong", "asset": "a.b"}, {"cause": "org_disagrees"}, {"cause": "nothing known"}, {"cause": None}, {"cause": "ai_wrong:wrong_source"}])
    assert [r["cause"] for r in rows] == ["wrong_source", "wrong_filter", "data_wrong", "org_disagrees", None] and [r["type"] for r in rows][-2:] == ["decision_brief", "reply"]
    assert made(verdict="ai_wrong")[0]["cause"] == "missing_knowledge" and [r["type"] for r in made(sub="wrong_source", only=True)] == ["reply"]


@pytest.mark.parametrize("verdict, types", {"belief_wrong": ["explanation"], "unresolved": ["reply"], "org_disagrees": ["decision_brief", "reply"]}.items())
def test_other_verdicts(verdict, types):
    rows = made(verdict, contributing=[{"cause": "ai_wrong:wrong_filter"}] if verdict != "org_disagrees" else [])
    assert [r["type"] for r in rows] == types and rows[-1]["target"] == rows[-1]["target"] != "Data governance" and rows[-1]["draft"]


@pytest.mark.parametrize("turn, types", [("sentinel_1", ["ontology_page"]), ("planted_1", ["ontology_page"]), ("t1", ["ontology_page", "reply"])])
def test_nobody_is_written_to_when_nobody_asked(turn, types):
    c = desk(known=KNOWN, path=route(), cited=(OTHER,), case={"domain": "sales", "turn_id": turn, "opened_at": "2026-04-15T10:00:00Z"})
    assert [r["type"] for r in steward.draft(c, {"verdict": "ai_wrong", "sub_cause": "wrong_source", "contributing": []})] == types


def test_a_brief_says_what_each_definition_is():
    said = lambda n, default, v, **kw: ("reconciler", "certified_definition", {"definition": n, "source": "s.sales.orders", "measure": f"{n}_amount", "aggregate": "sum", "is_default": default, "value": v, **kw})  # noqa: E731
    dual = ("reconciler", "dual_definition", {"metric": "net_revenue", "definitions": 2})
    text = one("org_disagrees", findings=[dual, said("net", True, 1000.0), said("gross", False, 1500.0)])["draft"]
    assert "- `net` (the default): sum of `net_amount`, from `s.sales.orders`. It gives 1,000" in text and "- `gross`: sum of `gross_amount`, from `s.sales.orders`. It gives 1,500" in text
    dark = one("org_disagrees", findings=[dual])["draft"]
    assert "could not be read" in dark and "ontology" in dark and "could not be read" not in text


def test_a_brief_for_data_governance():
    match = lambda n, v, default=False: ("reconciler", "definition_match", {"definition": n, "value": v, "matches": False, "is_default": default})  # noqa: E731
    found = [("reader", "rating_split", {"teams_up": ["alpha"], "teams_down": [], "ratings": 5}), ("reconciler", "dual_definition", {"metric": "net_revenue", "definitions": 3}), match("net", 1000.0, True), match("gross", 1500.0), match("none", None), ("verifier", "answer_correct", {"answer_value": 1234.0, "verified_value": 1234.0, "route": "sim"})]
    text = one("org_disagrees", findings=found)["draft"]
    assert all(x in text for x in ("3", "`net`", "`gross`", "`none`", "1,000", "1,500", "1,234")) and text.count("default") == 1 and "alpha" not in text, "a team of one person is not named"
    held = one("org_disagrees", findings=[*found, ("access_steward", "visibility_scoped", {"policies": 1, "kinds": ["row_filter"]})])["draft"]
    assert "1,500" not in held and "1,234" in held and "`gross`" in held
    assert "2" in one("org_disagrees", findings=found[2:4])["draft"] and "`" not in one("org_disagrees")["draft"].replace("`What", "")


@pytest.mark.parametrize("material, said", [("yes", "and that changed the figures"), ("unknown", "Whether that made the figures wrong is not known"), ("no", None)])
def test_a_brief_says_when_a_table_behind_the_figures_was_broken(material, said):
    sick = ("lineage", "source_unhealthy", {"asset": "main.gold.feed", "check": "quality", "age_hours": 3.0, "depth": 1, "cited": TABLE, "material": material, "at_turn": True})
    found = [("reconciler", "definition_match", {"definition": n, "value": v, "matches": False, "is_default": v == 1000.0}) for n, v in (("net", 1000.0), ("gross", 1500.0))]
    text = one("org_disagrees", findings=[*found, sick])["draft"]
    assert (f"Before you rule: `main.gold.feed` {'was not' if material == 'yes' else 'may not have been'} sound when the answer was given" in text) is bool(said) and (said or "`net`") in text
    assert "Before you rule" not in one("org_disagrees", findings=found)["draft"]


# ---- what an approver is warned of ----------------------------------------------------------------------------------------------------------------
def notes(**kw):
    made(sub=kw.pop("sub", "wrong_source"), cited=kw.pop("cited", (OTHER,)), **kw)
    return [(f["claim"], f["value"]) for f in made.ctx.store.select("findings", {"agent": "steward"}, order="created_at asc")]


def test_a_change_that_contradicts_another_definition():
    match = lambda n, default=False: ("reconciler", "definition_match", {"definition": n, "value": 1.0, "matches": False, "is_default": default})  # noqa: E731
    got = notes(findings=[match("net", True), match("gross"), match("gross"), match("list")])
    assert [v for c, v in got if c == "fix_conflict"] == [{"asset": TABLE, "with_definition": "gross"}, {"asset": TABLE, "with_definition": "list"}]
    assert [c for c, _ in notes(sub="wrong_filter", findings=[match("gross")])] == ["blast_radius"] and notes(sub="tool_error") == []


def test_a_change_that_contradicts_one_under_way():
    c = desk(known=KNOWN, path=route(), cited=(OTHER,), case={"domain": "sales", "opened_at": "2026-04-15T10:00:00Z"})
    base = {"part": "source", "to": "x.y.z", "metric": "net_revenue"}
    for k, (case, state, patch, ftype) in enumerate((("other", "watching", base, "ontology_page"), ("case1", "watching", base, "ontology_page"), ("other", "rejected", base, "ontology_page"), ("other", "approved", {**base, "to": TABLE}, "ontology_page"), ("other", "approved", {**base, "metric": "cost"}, "ontology_page"),
                                                     ("other", "approved", {**base, "part": "window"}, "agent_instruction"), ("other", "awaiting_approval", base, "agent_instruction"), ("other", "approved", None, "ontology_page"))):
        c.store.insert("fixes", {"fix_id": f"fix_{k}", "case_id": case, "type": ftype, "state": state, "patch": patch, "created_at": util.iso()})
    steward.draft(c, {"verdict": "ai_wrong", "sub_cause": "wrong_source", "contributing": []})
    assert sorted(f["value"]["with_definition"] for f in c.store.select("findings", {"claim": "fix_conflict"})) == ["fix_0", "fix_6"]


@pytest.mark.parametrize("sub, risky", [("wrong_source", True), ("wrong_filter", True), ("missing_knowledge", False), ("should_have_asked", False)])
def test_how_many_questions_a_change_would_touch(sub, risky):
    """Counted over the month before the case. A page that is added, or a question asked first, takes nothing away from what is right."""
    c = desk(known=KNOWN, path=route(), cited=(OTHER,), findings=[("hunter", "failure_region", {"tested": 2, "failed": 1, "failing_keys": ["f1"]})], case={"domain": "sales", "opened_at": "2026-04-15T10:00:00Z"})
    for key, asset, day, domain in (("k", OTHER, 14, "sales"), ("q1", OTHER, 14, "sales"), ("q1", OTHER, 13, "sales"), ("q2", TABLE, 14, "sales"), ("q3", "x.y", 14, "sales"), ("q4", OTHER, 14, "hr"), ("f1", OTHER, 14, "sales")):
        c.store.insert("turns_redacted", {"turn_id": f"{key}{day}{domain}", "pattern_key": key, "cited_assets": [asset], "time": f"2026-04-{day}T10:00:00Z", "domain": domain})
    for key, at in (("old", "2026-03-16T09:59:59Z"), ("edge", "2026-03-16T10:00:00Z")):
        c.store.insert("turns_redacted", {"turn_id": key, "pattern_key": key, "cited_assets": [OTHER], "time": at, "domain": "sales"})
    for key, asset, state in (("b1", OTHER, "active"), ("q1", OTHER, "active"), ("f1", OTHER, "active"), ("b2", OTHER, "retired"), ("b3", "x.y", "active")):
        c.store.insert("benchmark", {"benchmark_id": key, "pattern_key": key, "assets": [asset], "state": state})
    steward.draft(c, {"verdict": "ai_wrong", "sub_cause": sub, "contributing": []})
    v, = [f["value"] for f in c.store.select("findings", {"claim": "blast_radius"})]
    at_source = {"q1", "edge", "b1"} | ({"q2"} if sub == "wrong_source" else set())
    assert v == {"questions": len(at_source | {"k", "f1"}), "at_risk": len(at_source) * risky, "covered": 2 * risky}


def test_a_step_taken_again_says_it_once():
    c = desk(known=KNOWN, path=route(), cited=(OTHER,), case={"domain": "sales", "opened_at": "2026-04-15T10:00:00Z"})
    for _ in range(2):
        steward.draft(c, {"verdict": "ai_wrong", "sub_cause": "wrong_source", "contributing": []})
    assert c.store.count("findings", {"agent": "steward"}) == 1


# ---- replies ---------------------------------------------------------------------------------------------------------------------------------------
def test_a_reply_is_written_again_only_while_it_is_a_draft():
    rows = made(sub="wrong_source", findings=[WRONG])
    s, reply = made.ctx.store, rows[-1]
    s.insert("cases", {"case_id": "case1", "turn_id": "t1", "turn_ids": ["t1"]}), s.insert("verdicts", {"verdict_id": "v", "case_id": "case1", "verdict": "belief_wrong", "superseded": False, "contributing": [], "created_at": util.iso()})
    for change in ({"state": "awaiting_approval"}, {"type": "explanation"}):
        assert steward.refresh(s, {**reply, **change}) == {**reply, **change}
    s.update("fixes", {"fix_id": reply["fix_id"]}, {"draft": "Old words."})
    again = steward.refresh(s, {**reply, "draft": "Old words."})
    assert again["draft"] != "Old words." and s.get("fixes", reply["fix_id"])["draft"] == again["draft"] and steward.refresh(s, again) == again
    s.update("fixes", {"fix_id": reply["fix_id"]}, {"state": "awaiting_approval", "draft": "Being read."})
    assert steward.refresh(s, {**reply, "draft": "Being read."})["draft"] == "Being read." == s.get("fixes", reply["fix_id"])["draft"], "somebody has it open at the desk"


def test_a_question_to_the_person():
    c = desk(known=KNOWN, path=route(), findings=[WRONG])
    row = steward.draft_follow_up(c)
    assert row["type"] == "follow_up" and row["draft"] and c.store.get("fixes", row["fix_id"])["state"] == "drafted" and c.store.select("activity_log", {"action": "steward.follow_up"})[0]["subject"] == "case1"


def test_what_a_text_may_claim():
    """Every name in the lists is a sentence that exists, and a verdict without a wrong figure claims none."""
    flat = lambda names: {n for x in names for n in (x if isinstance(x, tuple) else (x,))}  # noqa: E731
    fixes = [{"type": truth.CORRECTIONS[0], "state": truth.SENT[0]}]
    said = lambda v, sub=None, more=(), fs=(): flat(steward.names_for({"verdict": v, "sub_cause": sub, "contributing": [{"cause": c} for c in more]}, list(fs)))  # noqa: E731
    assert "answer_was_wrong" in said("ai_wrong", "wrong_source") and not {"answer_was_wrong", "certified_figure"} & (said("ai_wrong", "should_have_asked") | said("ai_wrong", truth.NO_ANSWER[0])) and "say_which" in said("ai_wrong", "should_have_asked") and "say_which" not in said("ai_wrong", "wrong_source")
    assert "may_repeat" in said("ai_wrong", "wrong_source", fs=fixes) and "may_repeat" not in said("ai_wrong", "wrong_source") and "may_repeat" not in said("ai_wrong", "wrong_source", fs=[{**fixes[0], "state": "drafted"}])
    assert "still_unanswered" in said("ai_wrong", truth.NO_ANSWER[0]) and "still_wrong" in said("ai_wrong", "wrong_source") and "data_was_wrong" in said("ai_wrong", "wrong_source", ["data_wrong"]) and "data_was_wrong" not in said("ai_wrong", "wrong_source")
    assert "figure_was_right" in said("belief_wrong") and "cause_wrong_filter" in said("data_wrong", None, ["ai_wrong:wrong_filter"]) and not {"figure_was_right", "answer_was_wrong", "data_was_wrong"} & said("unresolved")


@pytest.mark.parametrize("a, b, same", [("a.b.c", "b.c", True), ("`A`.b.C", "a.b.c", True), ("c", "a.b.c", True), ("a.b.c", "a.x.c", False), (None, "a", False), ("a", None, False), ("", "", False), ("b.d", "a.b.c", False)])
def test_one_table_by_two_names(a, b, same):
    assert steward._same(a, b) is same is steward._same(b, a)


def test_lists_in_words():
    assert [steward._and(x) for x in ([], ["a"], ["a", "b"], ["a", "b", "c"])] == ["", "`a`", "`a` and `b`", "`a`, `b` and `c`"]
