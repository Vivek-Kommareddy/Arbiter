"""The page a reviewer reads: every finding said with its own numbers and the right way round, and the arithmetic behind the tables of the page."""
from datetime import timedelta

import pytest

from core import dossier, truth, util
from tests.behaviour.desk import BASE, START, Board


def said(claim, among=(), agent="x", **v):
    return dossier.describe({"claim": claim, "value": v, "agent": agent}, among)


def tried(**v):
    return dossier.trial(v)


OK = [("answer_incorrect", dict(verified_value=1000, answer_value=1250, difference=0.25, tolerance=0.02), ["1,000", "1,250", "25%", "2%"], ["agree"]), ("answer_incorrect", dict(verified_value=1000, answer_value=1250), ["1,000", "1,250"], ["%"]), ("answer_correct", dict(verified_value=1000, answer_value=1001), ["1,000", "1,001", "agree"], []),
      ("answer_incorrect", dict(verified_value=None, answer_value=1250), ["not on record"], ["1,250"]), ("answer_unverifiable", dict(reason="no_route"), ["no certified route"], []), ("answer_unverifiable", dict(reason="shape"), ["list"], []),
      ("sql_diff", dict(kind="none", found_measure="net_sales", found_source="a.b.c"), ["matches", "net sales", "a.b.c"], []), ("sql_diff", dict(kind="none", tables=["x.y", "z"]), ["matches", "x.y, z"], []), ("sql_diff", dict(kind="none"), ["matches", "the measure", "the certified table"], []), ("sql_diff", dict(kind="agent", found="agent:a", expected="agent:b"), ["by agent:a", "to agent:b"], []), ("sql_diff", dict(kind="agent", found="agent:a"), ["agent:a", "another one"], []),
      ("sql_diff", dict(kind="window", found="missing", expected="last_month"), ["sets no period", "last month"], []), ("sql_diff", dict(kind="window", found="other_value", expected="last_month"), ["could not be named"], []), ("sql_diff", dict(kind="window", found="last_week"), ["covers last week", "another one"], []), ("sql_diff", dict(kind="source", found="a.b", expected="c.d"), ["reads the table a.b", "reads c.d"], ["uses"]), ("sql_diff", dict(kind="measure", found="gross", expected="net"), ["uses the measure gross", "uses net"], ["reads"]), ("sql_diff", dict(kind="measure", found="missing", expected="net"), ["another measure", "uses net"], ["missing"]), ("sql_diff", dict(kind="source"), ["not on record"], []), ("sql_diff", dict(kind="unclear"), ["nothing is concluded"], []),
      ("context_cause", dict(sub_cause="wrong_source", asset="a.b", basis="coincidence", experiment="window_match"), ["Hinted at by", "a.b", "Other time windows"], ["Shown"]), ("context_cause", dict(sub_cause="wrong_source", basis="elimination", experiment="baseline"), ["Left over after"], []), ("context_cause", dict(sub_cause="wrong_source", basis="experiment", experiment="baseline"), ["Shown by"], []),
      ("no_context_cause", dict(experiments=0), ["no trial could be run"], []), ("no_context_cause", dict(experiments=1, observation="rows"), ["1 trial found", "only part of the rows"], ["trials"]), ("no_context_cause", dict(experiments=3), ["3 trials"], []), ("intermittent", dict(passes=2, runs=5, low=0.1, high=0.75), ["2 of 5 runs", "10%", "75%"], []), ("intermittent", dict(passes=0, runs=1, low=0.1), ["0 of 1 run."], ["%"]),
      ("source_unhealthy", dict(asset="a.b", check="freshness", age_hours=30, material="yes"), ["a.b is stale", "30 hours", "changed the figure"], []), ("source_unhealthy", dict(asset="a.b", check="freshness", age_hours=0, material="no"), ["0 hours", "did not change"], []), ("source_unhealthy", dict(asset="a.b", check="freshness"), ["had not been updated"], ["hours", "the figure"]), ("source_unhealthy", dict(asset="a.b", check="changed_just_before", age_hours=3), ["changed 3 hours before"], []), ("source_unhealthy", dict(asset="a.b", check="changed_just_before"), ["changed shortly before"], []),
      ("source_healthy", dict(assets=["a", "b"]), ["healthy", "a, b"], []), ("source_changed", dict(asset="a", operation="schema_change", hours_before=0), ["schema change", "0 hours before"], []), ("source_changed", dict(asset="a"), ["unknown", "before the answer"], ["hours"]), ("source_unknown", dict(asset="a", reason="no_history"), ["no history"], []), ("source_unknown", dict(asset="a"), ["no reason"], []), ("dual_definition", dict(metric="net_sales", definitions=2), ["Net sales", "2 certified definitions"], []),
      ("unit_or_scale_mismatch", dict(stated="missing"), ["not stated"], ["factor", "wrong"]), ("unit_or_scale_mismatch", dict(stated="wrong", factor=1000), ["is wrong", "1,000"], ["not stated"]), ("reconciles", dict(identity="sub_periods"), ["agrees", "shorter periods"], ["not agree"]), ("does_not_reconcile", dict(side="answer", identity="sum_of_parts"), ["answer does not agree"], []), ("does_not_reconcile", dict(side="verified"), ["certified figure does not agree"], []),
      ("definition_match", dict(definition="d2", is_default=True, value=5, matches=True), ["default definition d2", "5", "answer matches"], ["not match"]), ("definition_match", dict(definition="d2", value=0, matches=False), ["definition d2", "does not match"], ["default"]), ("definition_match", dict(definition="d2"), ["No figure"], []), ("resolved_request", dict(turns_used=3, metric="net_sales", window_start="2026-10-01", window_end="2026-11-01"), ["2 earlier questions", "net sales", "2026-10-01 to 2026-11-01"], []), ("resolved_request", dict(turns_used=2, window_start="2026-10-01"), ["1 earlier question"], ["2026", "questions"]), ("resolved_request", dict(turns_used=1), ["by itself"], []), ("resolved_request", dict(turns_used=0), ["by itself"], []),
      ("context_lost", dict(slot="segment"), ["dropped", "segment"], ["kept"]), ("context_overcarried", dict(slot="segment"), ["kept", "segment"], ["dropped"]), ("ambiguous_slot", dict(slot="metric", candidates=3), ["metric", "3 readings"], []), ("ambiguous_slot", dict(), ["request", "several"], []), ("visibility_scoped", dict(asset="a", mechanism="row_filter"), ["row filter", "can limit"], []),
      ("minimal_repair", dict(clause="window", value=5, target=5, matches=True, alternatives=1), ["Changing only the window", "the certified figure."], ["names no cause", "not the"]), ("minimal_repair", dict(clause="window", value=5, target=5, matches=True, alternatives=2), ["2 different changes", "names no cause"], []), ("minimal_repair", dict(clause="window", value=5, target=9, matches=False), ["gives 5", "not the certified 9"], []), ("no_single_repair", dict(tried=4), ["4 tried"], []), ("gap_part", dict(part="window", share=0.5), ["Period", "50%"], []), ("gap_part", dict(part="unexplained"), ["Not explained", "could not be measured"], ["%"]),
      ("sceptic_test", dict(outcome="survived", test="second_route"), ["held up", "second way"], []), ("sceptic_test", dict(outcome="broke"), ["broke"], [":"]), ("sceptic_test", dict(outcome="could_not_test"), ["could not be put"], []), ("blast_radius", dict(questions=1, at_risk=0), ["1 known question.", "nothing away"], ["questions"]), ("blast_radius", dict(questions=5, at_risk=1, covered=1), ["5 known questions", "1 of them was", "notice 1"], []), ("blast_radius", dict(questions=5, at_risk=2), ["2 of them were", "notice 0"], []),
      ("could_not_check", dict(what="history", reason="no_access"), ["history of the table", "may not read"], []), ("could_not_check", dict(what="route", reason="not_configured"), ["no certified route"], []), ("could_not_check", dict(what="route", reason="no_access"), ["Could not check the certified route", "may not read"], []), ("identity_differs", dict(identity="reader"), ["reader"], ["a service"]), ("identity_differs", dict(), ["a service identity"], []),
      ("failure_region", dict(tested=8, failed=3, rounds=2, failing_kinds=["time_window", "segment"]), ["3 of 8 related questions fail ", "time window, segment", "2 rounds"], []), ("failure_region", dict(tested=8, failed=1, rounds=1), ["1 of 8", "fails", "1 round."], ["("]), ("failure_region", dict(tested=4, failed=0, rounds=1, failing_kinds=["segment"]), ["Not one of 4"], ["segment"]), ("failure_region", dict(tested=0, failed=0, rounds=1), ["No related question"], ["round"]),
      ("impact", dict(tier=1, follow_ups=1, similar_turns=1), ["1 follow-up question was", "1 question like"], ["An answer in"]), ("impact", dict(tier=3, follow_ups=2, similar_turns=3, shared=True, notified=True), ["2 follow-up questions were", "3 questions like", "shared and sent as a notification"], ["scheduled", "artifact"]), ("impact", dict(tier=3, follow_ups=0, similar_turns=0, scheduled=True, artifact=True), ["No follow-up", "scheduled and saved as an artifact"], ["shared"]), ("rating_split", dict(ratings=4, follows_team_lines=True), ["4 ratings", "Some teams"], []), ("rating_split", dict(ratings=1), ["1 rating ", "do not differ"], []),
      ("stated_expectation", dict(direction="higher", expected_value=1300), ["higher figure", "1,300"], ["lower"]), ("stated_expectation", dict(direction="lower"), ["lower figure."], ["higher", "about"]), ("stated_expectation", dict(direction="different"), ["another figure"], []), ("deep_dive", dict(hypothesis="ai_wrong:wrong_source", outcome="refutes", probe="recompute", rank=1), ["wrong table", "rules it out", "working the figure out"], []), ("deep_dive", dict(hypothesis="data_wrong", outcome="supports", rank=1), ["bears it out", "no test"], []), ("deep_dive", dict(hypothesis="data_wrong", outcome="inconclusive", rank=1), ["could not tell"], []), ("skipped", dict(reason="budget"), ["Did not run", "budget"], []), ("check_conflict", dict(between="second_route"), ["Two independent checks"], []), ("fix_conflict", dict(asset="a", with_definition="d"), ["contradict", "d of a"], [])]


@pytest.mark.parametrize("claim, v, holds, lacks", OK)
def test_a_finding_is_said_with_its_own_numbers(claim, v, holds, lacks):
    s = said(claim, **v)
    assert all(h in s for h in holds) and not any(x in s for x in lacks), s


TRIALS = [(dict(name="baseline", outcome="supports", runs=3, passed=0), ["goes wrong again", "0 of 3 runs"], []), (dict(name="baseline", outcome="refutes", runs=1, passed=1), ["does not go wrong", "1 of 1 run "], []), (dict(name="baseline", outcome="inconclusive"), ["some of the time"], ["runs"]), (dict(name="access_removed", subject="a.b", outcome="supports", runs=3, passed=3), ["Without a.b", "comes right", "3 of 3"], []), (dict(name="access_removed", outcome="refutes"), ["Without one source", "still wrong", "not the cause"], []), (dict(name="access_removed", outcome="inconclusive", runs=3, passed=None), ["0 of 3", "does not settle"], []),
          (dict(name="rate_comparison", outcome="supports", runs=10, passed=6, subject="t"), ["6 right answers", "10 runs", "right more often"], ["no more"]), (dict(name="rate_comparison", outcome="refutes", runs=10, passed=0), ["0 right answers", "no more often"], []), (dict(name="rate_comparison", outcome="inconclusive", runs=10), ["too small"], ["10"]), (dict(name="window_match", outcome="supports", value=5, compared_with=7), ["7", "also the figure for another period"], ["5"]), (dict(name="metric_match", outcome="refutes", value=5, compared_with=7), ["another metric is 5", "answer, 7, is not"], []), (dict(name="metric_match", outcome="supports", value=5), ["is the figure for another metric"], ["5"]), (dict(name="window_match", outcome="refutes", compared_with=7), ["could not be compared"], ["7"]),
          (dict(name="sql_forensics", outcome="supports", subject="window"), ["departs", "(window)", "changes the figure"], ["Nothing"]), (dict(name="sql_forensics", outcome="refutes"), ["Nothing in the statement"], []), (dict(name="sql_forensics"), ["could not be told"], []), (dict(name="source_health", outcome="supports", subject="a.b"), ["a.b was not sound", "that changed the figure"], ["does not"]), (dict(name="source_health", outcome="refutes"), ["the table does not explain"], []), (dict(name="source_health"), ["A table may not have been sound", "not known"], []), (dict(name="ontology_lookup", outcome="supports", subject="net_sales"), ["holds no definition of net sales"], []), (dict(name="ontology_lookup", outcome="refutes"), ["holds a definition of this metric", "not the cause"], []), (dict(name="ontology_lookup"), ["could not be told"], []),
          (dict(name="status", subject="timeout"), ["error", ": timeout"], []), (dict(name="status"), ["before it gave an answer."], [":"]), (dict(name="clause_repair", subject="window", outcome="supports", value=5), ["only the period put right", "to 5"], []), (dict(name="clause_repair", subject="window", outcome="supports"), ["not known"], []), (dict(name="clause_repair", subject="window", outcome="refutes"), ["does not change"], []), (dict(name="clause_repair", subject="window"), ["could not be told"], []), (dict(name="clause_repair", value=5, compared_with=7), ["certified query", "gives 5", "gave 7"], []), (dict(name="clause_repair", value=0), ["gives 0."], ["gave"]), (dict(name="clause_repair", points_to="missing_knowledge"), ["measure the statement used", "could not be run"], ["certified query,"]),
          (dict(name="value_as_of", subject="a.b", value=5, compared_with=7), ["On a.b", "is 5", "against 7 today"], []), (dict(name="value_as_of"), ["the table", "no figure"], []), (dict(name="value_as_of", value=0), ["is 0."], ["today"]), (dict(name="ambiguity", subject="net_sales"), ['"net sales" has'], []), (dict(name="ambiguity"), ["The question has"], []), (dict(name="odd_one"), ["Odd one", "not on record"], []), (dict(), ["A trial"], [])]


@pytest.mark.parametrize("v, holds, lacks", TRIALS)
def test_a_trial_is_said_the_right_way_round(v, holds, lacks):
    s = tried(**v)
    assert all(h in s for h in holds) and not any(x in s for x in lacks), s
    assert said("experiment", **v) == s or not v.get("name")


@pytest.mark.parametrize("observation, unread, text", [
    ("unclear_sql", ["window", "measure"], "The measure and the period could not be read from the SQL, so a second cause cannot be ruled out."),
    ("unclear_sql", ["window"], "The period could not be read from the SQL, so a second cause cannot be ruled out."),
    ("unclear_sql", [], "Part of the SQL could not be read, so a second cause cannot be ruled out."),
    ("rows", ["window"], "The SQL reads only part of the rows. The cause that was found does not cover that."),
    ("none", [], "Part of the difference has no name. The cause that was found does not cover that.")])
def test_beside_a_named_cause_nobody_says_that_none_was_found(observation, unread, text):
    among = [{"claim": "context_cause", "value": {"sub_cause": "wrong_source"}}] + [{"claim": "sql_part", "value": {"part": p, "outcome": "cannot_tell" if p in unread else "same"}} for p in ("source", "window", "measure")]
    assert said("no_context_cause", among, experiments=0, observation=observation) == text
    assert said("no_context_cause", among[1:], experiments=0, observation=observation).startswith("No cause was found, and no trial could be run.")


def test_a_figure_that_moved_is_told_with_both_figures_and_no_judgement():
    text = said("source_unhealthy", asset="a.b", check="changed_just_before", age_hours=3, material="unknown", figure_before=900, figure_after=1000)
    assert text == "a.b changed 3 hours before the answer. The figure moved with it, from 900 to 1,000, and stayed. It may be a fault or a correction: nothing on record says which figure is right."


def test_names():
    assert [dossier.the(n, s) for n, s in (("verifier", False), ("verifier", True), ("lineage", False), ("forensic", True), ("friday", False), ("friday", True), ("context_keeper", False))] == ["the Verifier", "The Verifier", "the Lineage agent", "The Forensic agent", "FRIDAY", "FRIDAY", "the Context Keeper"]
    assert dossier.called("ai_wrong:wrong_source") == dossier.called("wrong_source") != dossier.called("ai_wrong") and dossier.called("new_thing") == "New thing" and dossier.num(None).endswith("not on record") and dossier.num(1234) == "1,234" and dossier.W("avg_roi_ID") == "average ROI ID"
    assert dossier.spoken({"cause": "wrong_source", "kind": "window", "x": 1}) == {"cause": f'"{dossier.called("wrong_source")}"', "kind": "period", "x": 1} and dossier.spoken({"kind": "new_kind", "cause": None}) == {"kind": "new kind", "cause": None}


# ---- the tables of the page -------------------------------------------------------------------------------------------------------------------
def test_each_cause_with_its_fix():
    v = {"verdict": "ai_wrong", "sub_cause": "wrong_source", "confidence": 0.9, "basis": "experiment", "contributing": [{"cause": "ai_wrong:wrong_source", "asset": "a.b", "confidence": 0.5}, {"cause": "data_wrong", "asset": "c.d", "confidence": 0.4, "basis": "x"}, {"cause": None}, {"cause": "wrong_filter", "confidence": 0.3}]}
    fix = lambda i, t, cause, state="drafted": {"fix_id": i, "type": t, "cause": cause, "state": state}  # noqa: E731
    a, b, c = dossier.every_cause(v, [fix("f0", "ontology_page", "wrong_source"), fix("f1", "agent_instruction", "ai_wrong:wrong_source", "approved"), fix("f2", "data_incident", "data_wrong"), fix("f3", "reply", "wrong_filter"), fix("f4", "ontology_page", None)])
    assert (a["cause"], a["asset"], a["confidence"], a["basis"], a["headline"], a["fix_id"], a["fix_state"]) == ("ai_wrong:wrong_source", "a.b", 0.9, "experiment", True, "f1", "approved") and "(a.b)" in a["sentence"] and "approved, not sent" in a["sentence"] and (b["cause"], b["asset"], b["fix_id"], b["headline"]) == ("data_wrong", "c.d", "f2", False) and (c["cause"], c["fix_id"]) == ("wrong_filter", None) and "No fix is drafted" in c["sentence"]
    one = lambda verdict, *fixes: dossier.every_cause({"verdict": verdict, "sub_cause": None, "confidence": 0.9}, list(fixes))[0]  # noqa: E731
    assert one("data_wrong", fix("f4", "data_incident", None))["fix_id"] == "f4" and "Nothing to send" in one("unresolved")["sentence"] and "No explanation" in one("belief_wrong")["sentence"] and one("belief_wrong", fix("e", "explanation", None))["fix_id"] == "e" and one("data_wrong", fix("e", "reply", None))["fix_id"] is None and dossier.every_cause(None, []) == []


def test_each_part_of_the_statement():
    rows = [dict(part="measure", outcome="same", expected="net", found="net", relation="none"), dict(part="window", outcome="cannot_tell", relation="shifted"), dict(part="window", outcome="different", expected_start="2026-10-01", expected_end="2026-11-01", found_start="2026-09-01", relation="shifted"), dict(part="filter", outcome="different", expected="region", relation="missing"), dict(part="odd_part", outcome="strange", relation="other")]
    out = dossier.sql_parts(rows)
    assert [r["outcome"] for r in out] == ["different", "different", "cannot_tell", "cannot_tell", "same"] and out[0]["expected"] == "2026-10-01 to 2026-11-01" and out[0]["found"] == "2026-09-01" and out[0]["sentence"] == "Period: 2026-09-01 instead of 2026-10-01 to 2026-11-01 (moved in time)." and out[0]["relation"] == "shifted" and out[1]["label"] == "Filter on region" and "the SQL does not" in out[1]["sentence"]
    assert "(moved in time)" in out[2]["sentence"] and out[3]["label"] == "Odd part" and "(" not in out[3]["sentence"] and out[4]["relation"] is None
    how = lambda rel: dossier.sql_parts([dict(part="filter", outcome="different", found="region", relation=rel)])[0]["sentence"]  # noqa: E731
    assert len({how(r) for r in ("missing", "extra", "negated", "other", "wider", "narrower", "shifted", None)}) == 8 and dossier.sql_parts([dict(part="measure", outcome="different")])[0]["sentence"] == "Measure: different from the certified route."


def test_how_the_distance_divides():
    check = {"answer_value": 150.0, "verified_value": 100.0}
    g = dossier.gap(check, [{"part": "window", "share": 0.6}, {"part": "filter", "value": 10.0, "share": 0.9}])
    assert g["difference"] == 50 and [(r["label"], r["value"]) for r in g["parts"]] == [("Period", 30.0), ("Filters", 10.0)] and g["unexplained"] == 10 and "30 of the difference (60%" in g["parts"][0]["sentence"]
    assert dossier.gap(check, [{"part": "window", "share": 0.6}, {"part": "unexplained", "value": 7.0}])["unexplained"] == 7 and dossier.gap(check, [{"part": "window"}])["unexplained"] is None and "part of the difference." in dossier.gap(check, [{"part": "window"}])["parts"][0]["sentence"] and dossier.gap(check, [{"part": "window", "value": 0.0, "share": 0.5}])["parts"][0]["value"] == 0
    assert dossier.gap(None, [{}]) is None and dossier.gap(check, []) is None and dossier.gap({"answer_value": 0.0, "verified_value": 5.0}, [{"part": "window", "share": 1.0}])["difference"] == -5 and dossier.gap({"answer_value": None, "verified_value": 5.0}, [{"part": "window"}]) is None and dossier.gap({"answer_value": 1.0, "verified_value": None}, [{"part": "window"}]) is None


# ---- what happens next ---------------------------------------------------------------------------------------------------------------------------------
def nxt(state, *fixes, verdict=None, cfg=BASE, stopped=False, **case):
    rows = [{"fix_id": f"f{k}", "type": t, "state": s, "created_at": "2026-11-02", "watch_until": None, "undo": {}, "approver": None, "handoff_ref": None, "handed_off_at": None, "updated_at": None, "title": "", "target": "", **(more[0] if more else {})} for k, (t, s, *more) in enumerate(fixes)]
    return dossier.what_next(cfg, {"case_id": "c", "state": state, "reopened": 0, "reopened_at": None, **case}, verdict, rows, stopped)


def test_who_acts_next():
    on = BASE.with_overrides({"features": {"outbound": True}})
    who = lambda *a, **kw: (lambda n: (n["who"], n["to"]))(nxt(*a, **kw))  # noqa: E731
    for s in ("open", "enrich", "investigate", "verdict"):
        assert who(s, ("ontology_page", "awaiting_approval")) == ("arbiter", None)
    assert nxt("open")["sentence"] != nxt("open", reopened=1)["sentence"] and who("review", ("ontology_page", "awaiting_approval")) == ("reviewer", None) and "question to the person" in nxt("review", ("follow_up", "awaiting_approval"))["sentence"] and "question to the person" not in nxt("review", ("ontology_page", "awaiting_approval"))["sentence"]
    assert who("act", ("ontology_page", "awaiting_approval"), ("reply", "check_at_target")) == ("approver", "/desk/f1") and who("act", ("ontology_page", "failed"), ("reply", "awaiting_approval")) == ("approver", "/desk/f1") and who("act", ("ontology_page", "approved"), ("reply", "failed")) == ("approver", "/desk/f1")
    assert "and 1 more" in nxt("act", ("ontology_page", "awaiting_approval"), ("reply", "awaiting_approval"))["sentence"] and "more" not in nxt("act", ("ontology_page", "awaiting_approval"))["sentence"]
    assert who("act", ("ontology_page", "approved")) == ("admin", None) and "switched off" in nxt("act", ("ontology_page", "approved"))["sentence"] and who("act", ("ontology_page", "approved"), cfg=on) == ("arbiter", None) and "everything is stopped" in nxt("act", ("ontology_page", "approved"), cfg=on, stopped=True)["sentence"] and who("act") == who("prove") == ("arbiter", None) and who("close") == (None, None)
    assert "until 2026-11-20" in nxt("close", ("ontology_page", "watching", {"watch_until": "2026-11-20T00:00"}), ("reply", "watching", {"watch_until": "2026-11-09T00:00"}))["sentence"] and "until" not in nxt("close", ("ontology_page", "watching"))["sentence"] and who("learn", ("ontology_page", "watching")) == ("arbiter", None)


def test_the_steps_of_a_case():
    steps = lambda *a, **kw: {s["sentence"]: s["done"] for s in nxt(*a, **kw)["steps"]}  # noqa: E731
    v = {"verdict": "ai_wrong", "reviewer": None}
    assert steps("open") == {"Looked into": False, "Verdict": False, "Closed": False} and steps("verdict")["Looked into"] is True and steps("review", verdict=v) == {"Looked into": True, "Verdict": True, "Read by a person": False, "Closed": False} and steps("act", verdict={**v, "reviewer": "ann"})["Read by a person"] is True and "Read by a person" not in steps("act", verdict=v) and steps("review", verdict={**v, "reviewer": "ann"})["Read by a person"] is False
    for s, approved, sent in (("drafted", False, False), ("awaiting_approval", False, False), ("approved", True, False), ("failed", True, False), ("check_at_target", True, False), ("handed_off", True, True), ("watching", True, True), ("confirmed", True, True)):
        got = steps("prove", ("ontology_page", s))
        assert (got["Fix approved"], got["Fix sent"]) == (approved, sent)
    assert steps("prove", ("ontology_page", "confirmed"), ("agent_instruction", "drafted"))["Fix sent"] is False and "Fix sent" not in steps("prove", ("ontology_page", "rejected")) and steps("close", ("reply", "handed_off"))["Person told"] is True and steps("close", ("reply", "drafted"))["Person told"] is False and "Person told" not in steps("close", ("reply", "rejected")) and "Fix sent" not in steps("close", ("reply", "drafted")) and steps("close")["Closed"] and steps("learn")["Closed"]
    old = steps("prove", ("ontology_page", "confirmed", {"created_at": "2026-11-01"}), reopened_at="2026-11-02", reopened=1)
    assert "Fix sent" not in old and "Fix sent" in steps("prove", ("ontology_page", "confirmed", {"created_at": "2026-11-02"}), reopened_at="2026-11-02", reopened=1)


def test_texts_that_have_not_left():
    b = Board()
    c = b.case()
    b.verdict(c)
    rows = [b.fix(c, "reply", "awaiting_approval"), b.fix(c, "reply", "handed_off"), b.fix(c, "ontology_page", "drafted"), b.fix(c, "recall_notice", "drafted")]
    assert set(dossier.told(b.store, rows)) == {rows[0]["fix_id"], rows[3]["fix_id"]} and set(dossier.told(b.store, rows, most=1)) == {rows[0]["fix_id"]} and dossier.unmet([{"sentence": "a", "true": False}, {"sentence": "b", "true": None}, {"sentence": "c", "true": True}]) == ["a"]


def test_who_may_see_the_figure():
    f = lambda claim, **v: {claim: [{"claim": claim, "value": v, "agent": "access_steward", "confidence": 0.9}]}  # noqa: E731
    assert dossier.visibility(f("visibility_full"))["state"] in ("full", "unknown") and dossier.visibility(f("visibility_scoped", asset="a.b", mechanism="row_filter"))["state"] == "scoped" and "a.b" in dossier.visibility(f("visibility_scoped", asset="a.b", mechanism="row_filter"))["sentence"] and dossier.visibility({})["state"] == "unknown" and "leaves the certified figure out" in dossier.visibility({})["sentence"]
    assert (dossier.visibility(f("visibility_full", assets=["a"]))["state"] == "full") == truth.sees_all({"findings": f("visibility_full", assets=["a"])["visibility_full"]})


# ---- the whole page ---------------------------------------------------------------------------------------------------------------------------------------------
def page():
    b = Board()
    c = b.case("review")
    b.add("reruns", case_id=c["case_id"], purpose="hunt", question="old", variant_kind="segment", judge="fail", cost=9.0)
    b.later()
    def find(agent, claim, cost=0.0, **v):
        return b.add("findings", case_id=c["case_id"], agent=agent, claim=claim, value=v, confidence=0.9, cost=cost)
    find("verifier", "answer_correct", verified_value=1.0, answer_value=1.0), find("verifier", "answer_incorrect", 0.1, verified_value=100.0, answer_value=150.0, difference=0.5, tolerance=0.02, route="metric_view")
    find("forensic", "sql_diff", kind="source", expected_source="a.b", found_source="A.B", expected_measure="net", found_measure="net", expected_window="last_month", found_window="missing", tables=["a.b"], joins=1)
    find("lineage", "source_unhealthy", asset="a.b", check="freshness", age_hours=30.0), find("lineage", "source_healthy", assets=["c.d", "e.f"])
    find("diagnoser", "experiment", name="baseline", outcome="supports", runs=3, passed=0), find("analyst", "deep_dive", 0.25, hypothesis="data_wrong", outcome="refutes", rank=1)
    find("hunter", "skipped", reason="flag_off"), find("sceptic", "skipped", reason="not_applicable"), find("steward", "skipped", reason="not_built")
    b.later()
    for q, kind, judges in (("one for john.doe@example.com", "segment", "ffp"), ("two", "segment", "fp"), ("three", "rewording", "f"), ("four", "rewording", "p")):
        for j in judges:
            b.add("reruns", case_id=c["case_id"], purpose="hunt", question=q, variant_kind=kind, judge="fail" if j == "f" else "pass", answer_value=5.0 if j == "f" else None, expected_value=7.0, cost=0.05)
    b.add("reruns", case_id=c["case_id"], purpose="baseline", question="x", judge="pass", cost=0.05)
    b.verdict(c, "ai_wrong", "wrong_filter", created_at=util.iso()), b.later()
    b.verdict(c, support={"for": ["answer_incorrect.verifier"], "against": ["source_unhealthy.lineage"]}, precedents=["p"], created_at=util.iso())
    b.add("beliefs", case_id=c["case_id"], step=2, posterior={"ai_wrong:wrong_source": 0.9, "data_wrong": 0.085, "no_fault": 0.015, "org_disagrees": 0.02}), b.add("beliefs", case_id=c["case_id"], step=1, posterior={"data_wrong": 1.0})
    rows = lambda t: b.store.select(t, {"case_id": c["case_id"]}, order="created_at asc")  # noqa: E731
    return b, c, dossier.build(b.store, b.cfg, c, rows("findings"), rows("verdicts"))


def test_a_page_with_everything_on_it():
    b, c, p = page()
    assert p["recompute"] == {"verified": 100.0, "answered": 150.0, "difference": 0.5, "tolerance": 0.02, "route": "metric_view", "agrees": False}
    stance = {s["claim"]: s["stance"] for s in p["statements"]}
    assert stance["answer_incorrect"] == "for" and stance["source_unhealthy"] == "against" and stance["sql_diff"] == "context" and "experiment" not in stance and "skipped" not in stance and "deep_dive" in stance
    assert [(r["dimension"], r["match"]) for r in p["sql"]["rows"]] == [("source", False), ("measure", True), ("window", False)] and p["sql"]["tables"] == ["a.b"] and p["sql"]["rows"][2]["found"] == "missing"
    assert [(e["name"], e["outcome"]) for e in p["experiments"]] == [("baseline", "supports"), ("deep_dive", "refutes")] and p["experiments"][0]["label"] == "Reproduce" and "data was wrong" in p["experiments"][1]["asks"]
    r = p["reach"]
    assert (r["tested"], r["failed"], r["rounds"], r["assets"]) == (4, 2, None, []) and r["by_kind"] == [{"kind": "rewording", "tested": 2, "failed": 1}, {"kind": "segment", "tested": 2, "failed": 1}] and [(v["runs"], v["failed"], v["fails"], v["answer"], v["expected"]) for v in r["variants"]] == [(1, 1, True, 5.0, 7.0), (3, 2, True, 5.0, 7.0), (1, 0, False, None, 7.0), (2, 1, False, 5.0, 7.0)] and "john.doe" not in str(r)
    assert [(s["asset"], s["healthy"], s["age_hours"]) for s in p["sources"]] == [("a.b", False, 30.0), ("c.d", True, None), ("e.f", True, None)]
    d = p["decision"]
    assert (d["verdict"], d["sub_cause"], d["precedents"], d["steps"], d["reviewer"]) == ("ai_wrong", "wrong_source", 1, 2, None) and [e["sub_cause"] for e in d["earlier"]] == ["wrong_filter"] and [x["hypothesis"] for x in d["belief"]] == ["ai_wrong:wrong_source", "data_wrong", "org_disagrees", "no_fault"] and d["ruled_out"] == ["no_fault"]
    assert p["cost"] == {"findings": 0.35, "reruns": 8, "rerun_cost": 0.4}
    g = " ".join(p["gaps"])
    assert "The Hunter did not run: it is switched off." in g and "Sceptic did not run" not in g and "Steward" not in g and "No person has reviewed" in g and "No question was asked again" not in g and p["next"]["who"] == "reviewer" and p["expectation"] is None


def test_a_page_with_little_on_it():
    b = Board()
    c = b.case("act")
    find = lambda claim, **v: b.add("findings", case_id=c["case_id"], agent="verifier", claim=claim, value=v, confidence=0.9)  # noqa: E731
    rows = [find("answer_correct", verified_value=1.0, answer_value=1.0), find("failure_region", tested=9, failed=4, rounds=2, assets=["a.b"]), find("sql_diff", kind="agent", expected_agent="agent:A", found_agent="agent:a", expected_source="x"), find("answer_unverifiable", reason="no_route"), find("sql_unavailable", reason="no_sql"), find("identity_differs")]
    v = b.verdict(c, reviewer="ann")
    p = dossier.build(b.store, b.cfg, c, rows, [v])
    assert p["recompute"]["agrees"] is True and (p["reach"]["tested"], p["reach"]["failed"], p["reach"]["rounds"], p["reach"]["assets"], p["reach"]["variants"]) == (9, 4, 2, ["a.b"], []) and [(r["dimension"], r["match"]) for r in p["sql"]["rows"]] == [("source", None), ("agent", True)]
    g = " ".join(p["gaps"])
    assert "No question was asked again" in g and "no certified route exists" in g and "no SQL" in g and "service identity" in g and "No person has reviewed" not in g and p["cost"]["reruns"] == 0
    old = b.verdict(c, superseded=True)
    assert dossier.build(b.store, b.cfg, c, [], [old])["decision"]["decided_at"] == old["created_at"] and dossier.build(b.store, b.cfg, c, [], [])["decision"] is None and START + timedelta(0) == START
