"""The evidence dossier, the experiment trail and the played demo history. Invented data only."""
import collections

from app.backend import agents_view, views
from board.findings import CLAIMS
from board import schema as board_schema
from core import approvals, dossier, pipeline, util
from fixtures import history


def _case(world, **where):
    rows = world.store.select("cases", where)
    assert rows, f"no case with {where}"
    return rows[0]


def test_every_claim_type_has_a_sentence_built_from_its_typed_values(stage3):
    for claim in CLAIMS:
        if claim != "experiment":       # an experiment always carries its name; see the trail test
            assert dossier.describe({"claim": claim, "value": {}}).strip(), claim
    for f in stage3.store.select("findings"):
        assert dossier.describe(f).strip()


def test_the_diagnoser_leaves_a_trail_of_what_it_tried_and_the_rules_do_not_read_it(stage3):
    store = stage3.store
    trials = store.select("findings", {"claim": "experiment"})
    assert trials and {t["agent"] for t in trials} == {"diagnoser", "lineage"}
    assert {t["value"]["outcome"] for t in trials} >= {"supports", "refutes"}, "a trail records what was ruled out as well as what was found"
    for v in store.select("verdicts"):
        named = (v["support"] or {}).get("for", []) + (v["support"] or {}).get("against", [])
        assert not [s for s in named if s.startswith("experiment")], "the trail is for people; the verdict rests on the cause, not on the trail"


def test_the_dossier_compares_the_sql_part_by_part_and_marks_what_differs(stage3):
    store = stage3.store
    case = _case(stage3, sub_cause="wrong_metric_definition", state="prove")
    ev = views.case_detail(store, stage3.cfg, case["case_id"], None, True)["evidence"]
    rows = {r["dimension"]: r for r in ev["sql"]["rows"]}
    assert rows["measure"]["match"] is False and rows["measure"]["expected"] != rows["measure"]["found"]
    assert rows["source"]["match"] is True
    assert ev["recompute"]["agrees"] is False and ev["recompute"]["difference"] > ev["recompute"]["tolerance"]
    assert ev["decision"]["rule"] and ev["decision"]["for"]
    assert ev["reach"]["tested"] >= ev["reach"]["failed"] >= 1
    assert all(set(v) >= {"question", "kind", "runs", "failed", "fails"} for v in ev["reach"]["variants"])


def test_the_dossier_says_what_it_does_not_show(make_world):
    world = make_world()
    world.investigate()        # reruns off
    case = _case(world, cause="ai_wrong")
    ev = views.case_detail(world.store, world.cfg, case["case_id"], None, True)["evidence"]
    assert any("asked again" in g for g in ev["gaps"]), ev["gaps"]
    assert any("No person has reviewed" in g for g in ev["gaps"])


def test_a_reworded_question_in_the_dossier_is_redacted_like_any_other_text(stage3):
    store = stage3.store
    case = _case(stage3, cause="ai_wrong")
    store.insert("reruns", {"rerun_id": util.new_id("rr"), "case_id": case["case_id"], "fix_id": None, "purpose": "hunt", "variant_kind": "rewording",
                            "question": "Show net revenue for member Maria Okonkwo-Reyes, MRN 4471-2231", "pattern_key": "k", "identity": "t", "phase": "",
                            "answer": "", "answer_value": 1.0, "expected_value": 2.0, "judge": "fail", "cost": 0.0, "created_at": util.iso()})
    ev = views.case_detail(store, stage3.cfg, case["case_id"], None, True)["evidence"]
    text = " ".join(v["question"] for v in ev["reach"]["variants"])
    assert "Okonkwo" not in text and "4471" not in text


def test_an_agent_report_on_the_board_states_what_was_found(stage3):
    store = stage3.store
    case = _case(stage3, sub_cause="wrong_metric_definition")
    reports = [m for m in agents_view.investigation(store, case["case_id"])["messages"] if m["kind"] == "report"]
    by = {m["sender"]: m for m in reports}
    assert "Recomputed" in by["verifier"]["text"] and "the answer said" in by["verifier"]["text"]
    assert by["diagnoser"].get("trials"), "the diagnoser's report lists its experiments"
    assert not [m for m in reports if m["text"].startswith("Found: ")]


def test_a_rejected_fix_moves_its_case_instead_of_leaving_it_parked(stage3):
    store, p = stage3.store, stage3.platform
    fix = next(f for f in store.select("fixes", {"state": "awaiting_approval"}) if f["type"] in ("ontology_page", "agent_instruction"))
    approvals.decide(store, stage3.base, p, fix["fix_id"], "approver@example.invalid", "rejected", "The draft names the wrong owner team.")
    pipeline.run(store, stage3.base, p)
    assert store.get("cases", fix["case_id"])["state"] == "review", "a rejected draft sends the case to a reviewer"


def test_the_played_history_is_spread_over_its_days_and_uses_only_the_product(store, cfg):
    stats = history.play(store, cfg, days=16, seed_value=5)
    cases = store.select("cases")
    assert len(cases) >= 20 and len({c["opened_at"][:10] for c in cases}) >= 10, "cases open on many different days"
    states = collections.Counter(f["state"] for f in store.select("fixes"))
    assert states["handed_off"] + states["confirmed"] + states["watching"] > 0, "outbound was turned on by an admin and fixes were sent"
    assert states["reverted"] >= 1 and stats["rolled_back"] >= 1
    try:
        history.play(store, cfg, days=3)
        raise AssertionError("a history is only played into an empty store")
    except ValueError:
        pass
    acts = collections.Counter(a["action"] for a in store.select("activity_log"))
    for action in ("features.changed", "fix.approved", "verdict.confirmed"):
        assert acts[action], action
    # every approval in the history went through the desk with a named person and a written reason
    for a in store.select("approvals"):
        assert a["approver"] and len(a["reason"] or "") >= 10
    # the clock is back on real time and nothing is dated in the future
    assert abs((util.now() - __import__("datetime").datetime.now(__import__("datetime").timezone.utc)).total_seconds()) < 5
    latest = max(a["time"] for a in store.select("activity_log"))
    assert latest <= util.iso()
    # verdicts take simulated minutes, not zero
    waits = []
    for c in cases:
        v = store.select("verdicts", {"case_id": c["case_id"]}, order="created_at asc", limit=1)
        if v:
            waits.append((util.parse_ts(v[0]["created_at"]) - util.parse_ts(c["opened_at"])).total_seconds())
    assert sorted(waits)[len(waits) // 2] > 10


def test_team_sizes_follow_the_clock_so_a_grown_team_is_named_again(stage3):
    from datetime import timedelta
    from core import privacy
    store = stage3.store
    team = max(privacy.team_sizes(store).items(), key=lambda kv: kv[1])[0]
    store._team_sizes = (util.now().timestamp(), {team: 1})                       # what an app that started on day one remembers
    assert privacy.safe_team(store, team, 5) == "a small team"
    try:
        util.set_now(util.now() + timedelta(minutes=11))
        assert privacy.safe_team(store, team, 5) == team
    finally:
        util.set_now(None)


def test_agents_question_each_other_from_typed_findings_and_open_points_become_gaps(stage3):
    from agents.friday import crossexam
    store = stage3.store
    asked = store.select("messages", {"kind": "objection"})
    answered = {m["reply_to"]: m for m in store.select("messages", {"kind": "answer"})}
    assert asked and all(answered[m["message_id"]]["sender"] == m["recipient"] for m in asked), "the agent that was asked is the one that answers"
    assert all("friday" not in (m["sender"], m["recipient"]) for m in asked)

    f = lambda agent, claim, **v: {"agent": agent, "claim": claim, "value": v}  # noqa: E731
    bad_table = [f("verifier", "answer_correct", verified_value=5.0), f("diagnoser", "source_unhealthy", asset="main.a.b")]
    assert [(x["sender"], x["outcome"]) for x in crossexam.examine(bad_table)] == [("diagnoser", "conceded")]
    unexplained = [f("forensic", "sql_diff", kind="none"), f("verifier", "answer_incorrect", answer_value=4.0, verified_value=5.0)]
    assert [x["outcome"] for x in crossexam.examine(unexplained)] == ["open"]
    explained = unexplained + [f("diagnoser", "context_cause", sub_cause="missing_knowledge")]
    assert [x["outcome"] for x in crossexam.examine(explained)] == ["upheld"]
    assert crossexam.examine([f("verifier", "answer_correct", verified_value=5.0)]) == [], "agents that agree have nothing to argue about"


def test_the_verdict_does_not_depend_on_the_argument(stage3, monkeypatch):
    from agents.friday import crossexam
    case = _case(stage3, cause="ai_wrong")
    from rules import engine
    found = stage3.store.select("findings", {"case_id": case["case_id"]})
    before = engine.decide(found)
    crossexam.post(stage3.store, case["case_id"], found)
    after = engine.decide(stage3.store.select("findings", {"case_id": case["case_id"]}))
    assert (before["verdict"], before["sub_cause"]) == (after["verdict"], after["sub_cause"])


def test_politeness_around_a_question_does_not_split_one_problem_into_several():
    plain = util.pattern_key("What was net revenue last month?")
    for asked in ("Hi, What was net revenue last month?", "What was net revenue last month? Thanks", "Quick one: What was net revenue last month?",
                  "I need this today: What was net revenue last month?", "Hello team, for my report: what was the net revenue figure last month? Thank you!"):
        assert util.pattern_key(asked) == plain, asked
    assert util.pattern_key("What was net revenue today?") != util.pattern_key("What was net revenue?"), "a time word inside the question still counts"


def test_one_wrong_answer_is_recalled_once_whichever_cases_find_it(store, cfg):
    history.play(store, cfg, days=10, seed_value=5)
    seen = collections.defaultdict(list)
    for r in store.select("recalls"):
        seen[r["turn_id"]].append(r["corrected_value"])
    assert seen
    for figures in seen.values():
        known = [x for x in figures if x is not None]
        assert len(figures) - len(known) <= 1 and len(set(known)) == len(known), figures


def test_a_case_reopened_by_a_nightly_check_still_shows_its_question(stage3):
    store = stage3.store
    case = _case(stage3, cause="ai_wrong")
    store.insert("turns", {**store.get("turns", case["turn_id"]), "turn_id": "sentinel_abc123", "question": "What was net revenue for MRN 4471-2231?", "channel": "arbiter"})
    store.update("cases", {"case_id": case["case_id"]}, {"turn_id": "sentinel_abc123"})
    q = next(c for c in views.case_rows(store, store.select("cases")) if c["case_id"] == case["case_id"])["question"]
    assert "net revenue" in q and "4471" not in q


def test_a_second_recall_sweep_does_not_pay_for_the_same_checks_again(stage3, monkeypatch):
    from core import recalls
    store, p = stage3.store, stage3.platform
    case = _case(stage3, sub_cause="wrong_metric_definition")
    recalls.sweep(store, stage3.cfg, p, case)
    last = store.select("activity_log", {"action": "recall.sweep", "subject": case["case_id"]}, order="time desc")[0]
    assert last["detail"]["checked"], "a sweep remembers which questions it covered, as fingerprints"
    asked = []
    real = p.verify
    monkeypatch.setattr(p, "verify", lambda q, t: asked.append(t) or real(q, t))
    recalls.sweep(store, stage3.cfg, p, case)
    since = util.iso(util.parse_ts(last["time"]) - __import__("datetime").timedelta(hours=6))
    assert all(t >= since for t in asked), "only answers given since the last sweep are checked"


def test_the_simulated_clock_never_passes_the_present():
    from datetime import datetime, timedelta, timezone
    try:
        util.set_clock(datetime.now(timezone.utc) - timedelta(minutes=5))
        util.advance(86400)
        assert abs((util.now() - datetime.now(timezone.utc)).total_seconds()) < 2
    finally:
        util.set_clock(None)


def test_a_fix_that_stops_working_gets_a_new_draft_and_a_person_instead_of_closing_silently(make_world):
    from board.cases import open_case
    from core import pipeline
    w = make_world(reruns=True, outbound=True, investigate=True)
    store, case = w.store, w.approve_all(w.case_for("D1")["case_id"])
    cid = case["case_id"]
    first = {f["fix_id"] for f in store.select("fixes", {"case_id": cid})}
    from core.log import set_setting
    set_setting(store, "sim.fixed", [], "test")                                    # a model update undoes the shipped change
    turn = dict(store.get("turns", case["turn_id"]), turn_id="tr-again", time=util.iso())
    store.insert("turns", turn)
    store.insert("findings", {"finding_id": "stale", "case_id": cid, "agent": "analyst", "claim": "deep_dive", "value": {}, "evidence": [], "confidence": 0.6, "cost": 0.0, "created_at": "2020-01-01T00:00:00.000Z"})
    assert open_case(store, turn, "thumbs_down") == (cid, "reopened")
    from core import queue
    queue.enqueue(store, "advance", cid)
    pipeline.run(store, w.base, w.platform)
    assert store.get("cases", cid)["state"] in ("prove", "review"), "the case stays open until a person has decided"
    if store.get("cases", cid)["state"] == "review":
        pipeline.review(store, w.base, w.platform, cid, "rev@example.invalid", "confirmed", "Same cause as before; the change was lost.")
    new = [f for f in store.select("fixes", {"case_id": cid}) if f["fix_id"] not in first and f["type"] not in ("reply", "recall_notice", "follow_up")]
    assert new and new[0]["state"] == "awaiting_approval" and "Tried before" in new[0]["draft"]
    check = next(c for c in new[0]["auto_checks"] if c["name"] == "first_attempt")
    assert not check["ok"], "auto mode never repeats a fix that failed"
    assert not store.select("findings", {"finding_id": "stale"}), "a new investigation starts from an empty board"


def test_a_complaint_that_joins_a_case_in_review_does_not_look_like_stuck_work(make_world):
    from core import health
    w = make_world(investigate=True)
    case = w.store.select("cases", {"state": "review"})[0]
    w.store.update("cases", {"case_id": case["case_id"]}, {"updated_at": util.ago(hours=5)})
    assert health.snapshot(w.store, w.cfg)["queue"]["oldest_queued_minutes"] < 60


def test_what_a_reviewer_writes_fits_the_verdict_they_agree_with(store, cfg):
    """The page shows the comment next to the verdict. One that spoke of a stale table under a wrong measure read as a mistake."""
    history.play(store, cfg, days=16, seed_value=5)
    said = [(v["sub_cause"] or v["verdict"], store.get("staff_notes", v["review_reason"])["text"]) for v in store.select("verdicts", {"review_outcome": "confirmed"})]
    assert len(said) >= 10
    for cause, note in said:
        assert note in (*history.CONFIRM[cause], history.OVERTURN.get(cause)), (cause, note)          # the second: a verdict this person corrected
    assert set(history.CONFIRM) == {*board_schema.SUB_CAUSES, *board_schema.VERDICTS} - {"ai_wrong"}
