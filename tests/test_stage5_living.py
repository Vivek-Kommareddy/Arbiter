"""Stage 5 exit test: a planted bad case is caught without help. Plus auto mode."""
import pytest

from agents.auditor import agent as auditor
from agents.librarian import agent as librarian
from core import approvals, controls, living, pipeline, util
from core.log import set_setting, setting
from rules import engine, precedents

ADMIN = "admin@example.invalid"


def auto_fixed(w, ftype="ontology_page"):
    """The case whose fix auto mode shipped, and that fix."""
    fix = next(f for f in w.store.select("fixes", {"type": ftype}, order="created_at asc") if f["mode"] == "auto")
    return w.store.get("cases", fix["case_id"]), fix


def test_exit_a_planted_bad_case_is_caught_without_help(make_world):
    w = make_world(reruns=True, investigate=True)
    case_id = auditor.plant(w.store, w.base, w.platform)
    assert case_id and w.store.get("cases", case_id)["planted"]
    pipeline.advance(w.store, w.base, w.platform, case_id)                 # no hint, no human
    case = w.store.get("cases", case_id)
    assert case["state"] == "close" and "caught" in case["note"]
    assert w.store.select("findings", {"case_id": case_id, "claim": "answer_incorrect"})
    assert not w.store.select("fixes", {"case_id": case_id})                # a planted case never produces an outbound action
    report = auditor.report(w.store, w.base)
    assert report["planted_caught"] == 1 and report["planted_missed"] == 0


def test_a_missed_planted_case_is_an_alarm(make_world, monkeypatch):
    w = make_world(reruns=True, investigate=True)
    from agents.verifier.agent import Verifier
    from board.findings import Finding
    monkeypatch.setattr(Verifier, "run", lambda self, ctx: [Finding("verifier", "answer_correct", {"verified_value": 1.0, "answer_value": 1.0, "route": "sim"})])
    case_id = auditor.plant(w.store, w.base, w.platform)
    pipeline.advance(w.store, w.base, w.platform, case_id)
    assert "MISSED" in w.store.get("cases", case_id)["note"]
    assert any(a["kind"] == "planted_missed" for a in approvals.alerts(w.store))


# ---- auto mode: an admin turns it on, one fix type at a time -------------------------------
def _auto(w, ftype, rehearse=True):
    w.flags(auto_mode=True, outbound=True)
    if rehearse:
        assert approvals.rehearse_rollback(w.store, w.base, w.platform, ftype, ADMIN)
    approvals.set_mode(w.store, w.base, ftype, ADMIN, mode="auto")


def test_auto_mode_ships_off_and_manual_is_the_default(cfg):
    assert cfg.flag("auto_mode") is False and cfg.flag("outbound") is False and cfg.flag("reruns") is False
    assert {t["mode"] for t in cfg.get("approval.types").values()} == {"manual"}


def test_auto_mode_passes_a_proven_fix_and_logs_it_like_a_person(make_world):
    w = make_world(reruns=True)
    _auto(w, "ontology_page")
    w.investigate()
    case, fix = auto_fixed(w)
    assert fix["mode"] == "auto" and fix["approver"] == "policy" and fix["state"] == "watching"
    assert all(c["ok"] for c in fix["auto_checks"]) and [c["name"] for c in fix["auto_checks"]] == ["policy", "proof_passed", "confidence_met", "undo_exists", "first_attempt", "logged_like_a_person"]
    record = w.store.select("approvals", {"fix_id": fix["fix_id"]})[0]
    assert record["mode"] == "auto" and record["policy"]["thresholds"]["min_confidence"] == 0.85 and record["shown"]["proof"]["status"] == "passed"
    # The reply is a different fix type and is still manual: it waits for a person.
    reply = next(f for f in w.store.select("fixes", {"case_id": case["case_id"]}) if f["type"] == "reply")
    assert reply["state"] == "awaiting_approval" and reply["mode"] == "manual"


def test_auto_mode_holds_each_condition(make_world):
    # No rehearsed rollback: undo does not exist, so a person decides.
    w = make_world(reruns=True)
    _auto(w, "ontology_page", rehearse=False)
    w.investigate()
    fix = next(f for f in w.store.select("fixes", {"type": "ontology_page"}))
    assert fix["state"] == "awaiting_approval" and not next(c for c in fix["auto_checks"] if c["name"] == "undo_exists")["ok"]
    # Threshold above the verdict's confidence: a person decides.
    w = make_world(reruns=True)
    _auto(w, "ontology_page")
    approvals.set_mode(w.store, w.base, "ontology_page", ADMIN, min_confidence=0.99)
    w.investigate()
    assert all(f["state"] == "awaiting_approval" for f in w.store.select("fixes", {"type": "ontology_page"}))
    # No proof (reruns off): a person decides.
    w = make_world()
    _auto(w, "ontology_page")
    w.investigate()
    fixes = w.store.select("fixes", {"type": "ontology_page"})
    assert fixes and all(f["state"] == "awaiting_approval" and not f["auto_checks"][1]["ok"] for f in fixes)
    # Master switch off: every type is manual, whatever its own setting.
    w = make_world(reruns=True)
    _auto(w, "ontology_page")
    w.flags(auto_mode=False)
    w.investigate()
    assert all(f["mode"] == "manual" for f in w.store.select("fixes", {"type": "ontology_page"}))


def test_one_overturned_verdict_returns_the_fix_type_to_manual(make_world):
    w = make_world(reruns=True)
    _auto(w, "ontology_page")
    w.investigate()
    case, _ = auto_fixed(w)
    pipeline.second_look(w.store, w.base, case["case_id"], "rev@example.invalid", False, "The certified view was itself wrong that week.", verdict="data_wrong")
    policy = approvals.type_policy(w.cfg, "ontology_page")
    assert policy["mode"] == "manual" and policy["suspended"]["reason"]
    assert any(a["kind"] == "auto_suspended" for a in approvals.alerts(w.store))


def test_a_fix_that_did_not_help_reopens_the_case_and_suspends_auto(make_world):
    from core import fixes as fixlib, util
    w = make_world(reruns=True)
    _auto(w, "ontology_page")
    w.investigate()
    case, fix = auto_fixed(w)
    w.store.update("fixes", {"fix_id": fix["fix_id"]}, {"watch_until": util.ago(hours=1), "handed_off_at": util.ago(days=20)})
    key = next(f["value"]["failing_keys"] for f in w.store.select("findings", {"case_id": case["case_id"], "claim": "failure_region"}))[-1]
    w.store.update("turns_redacted", {"turn_id": case["turn_id"]}, {"time": util.ago(days=40)})
    turns, scores = [], []
    for i in range(200):            # what people reacted to: half in the region, half elsewhere, each half before and half after the fix
        late, other = i % 2 == 0, i % 4 > 1
        bad = i % 5 == 0 or (late and not other)        # one answer in five fails throughout, and in the region all of them after the fix
        turns.append({"turn_id": f"w{i}", "time": util.ago(days=10 if late else 30), "pattern_key": "untouched" if other else key, "domain": case["domain"], "status": "ok", "cited_assets": []})
        scores.append({"turn_id": f"w{i}", "satisfaction": 0.1 if bad else 0.9, "basis": ["thumb_down" if bad else "thumb_up"]})
    w.store.insert("turns_redacted", turns)
    w.store.insert("scores", scores)
    out = fixlib.watch(w.store, w.cfg, w.platform)
    assert out and out[0]["helped"] is False
    assert w.store.get("cases", case["case_id"])["reopened"] == 1
    assert approvals.type_policy(w.cfg, "ontology_page")["mode"] == "manual"


def test_earned_autonomy_recommends_and_the_admin_decides(make_world):
    w = make_world(reruns=True, outbound=True, investigate=True)
    set_setting(w.store, "thresholds", {"earned_autonomy_clean_runs": 3}, "test")
    for case in [c for c in w.store.select("cases") if c["cause"] == "data_wrong"]:
        if case["state"] == "review":
            pipeline.review(w.store, w.base, w.platform, case["case_id"], "rev@example.invalid", "confirmed", "The table had stopped loading.")
        w.approve_all(case["case_id"])
    rows = {r["type"]: r for r in approvals.earned_autonomy(w.store, w.base)}
    assert rows["data_incident"]["recommended"] and rows["data_incident"]["mode"] == "manual"     # recommended, not switched
    assert not rows["ontology_page"]["recommended"]


def test_stop_switch_halts_reruns_and_outbound_at_once(make_world):
    w = make_world(reruns=True, outbound=True, investigate=True)
    controls.set_stop(w.store, True, ADMIN, "investigating a fault")
    assert controls.reruns_allowed(w.store, w.cfg) == "stopped"
    fix = w.store.select("fixes", {"state": "awaiting_approval", "type": "data_incident"})[0]
    held = approvals.decide(w.store, w.base, w.platform, fix["fix_id"], "approver@example.invalid", "approved", "Approved while the switch is on.")
    assert held["state"] == "approved"                      # recorded, not sent
    controls.set_stop(w.store, False, ADMIN)
    assert approvals.release_held(w.store, w.base, w.platform) == 1


def test_pulse_falls_back_to_safe_mode_when_a_dependency_breaks(make_world):
    w = make_world(reruns=True)
    assert living.pulse(w.store, w.base, w.platform)["ok"]
    w.store._run("DROP TABLE src_genie_one_traces", [])
    out = living.pulse(w.store, w.base, w.platform)
    assert not out["ok"] and out["safe_mode"] and controls.reruns_allowed(w.store, w.cfg) == "stopped"


def test_immune_memory_a_binding_decision_settles_the_same_dispute_once(make_world):
    w = make_world(investigate=True)
    case = w.case_for("O1")
    pid = precedents.record_ruling(w.store, case["metric"], case["domain"], "Finance's definition is the organisation's.", "gov@example.invalid", "Agreed by both teams.", question=case)
    assert precedents.for_case(w.store, case) == []              # an admin has not approved it
    precedents.put_in_force(w.store, pid, "admin@example.invalid")
    v = engine.decide(w.store.select("findings", {"case_id": case["case_id"]}), precedents=precedents.for_case(w.store, case))
    assert v["rule"] == "binding_precedent" and v["verdict"] == "org_disagrees" and v["confidence"] >= 0.95


def test_a_closed_case_reopens_when_the_pattern_fails_again_after_its_fix(make_world):
    from board.cases import open_case
    from core import util
    w = make_world(reruns=True, outbound=True, investigate=True)
    case = w.approve_all(w.case_for("D1")["case_id"])
    turn = dict(w.store.get("turns", case["turn_id"]), turn_id="tr-again", time=util.iso())
    w.store.insert("turns", turn)
    case_id, what = open_case(w.store, turn, "thumbs_down")
    assert (case_id, what) == (case["case_id"], "reopened") and w.store.get("cases", case_id)["state"] == "investigate"


def test_librarian_digest_and_patterns_hold_no_raw_data(make_world):
    w = make_world(reruns=True, outbound=True, investigate=True)
    for scenario in ("D1", "D2", "S1"):
        case = w.case_for(scenario)
        if case["state"] == "review":
            pipeline.review(w.store, w.base, w.platform, case["case_id"], "rev@example.invalid", "confirmed", "The table had stopped loading.")
        w.approve_all(case["case_id"])
    out = librarian.run(w.store, w.base)
    assert out["patterns"] >= 3 and out["owners"]
    patterns = setting(w.store, "memory.patterns")
    assert all(set(p) == {"domain", "verdict", "sub_cause", "signatures", "cases", "last_seen"} for p in patterns)


def test_champion_and_challenger_run_silently_on_known_cases(make_world):
    w = make_world(investigate=True)
    for case in w.store.select("cases", {"state": "review"}):
        pipeline.review(w.store, w.base, w.platform, case["case_id"], "rev@example.invalid", "confirmed", "Agreed after reading the evidence.")
    champion = engine.load_rules()
    challenger = dict(champion, version="challenger-test", order=[r for r in champion["order"] if r != "belief_wrong"])
    before = w.store.count("verdicts")
    out = living.champion_challenger(w.store, challenger)
    assert out["cases"] >= 3 and out["champion"]["rate"] == 1.0 and out["challenger"]["rate"] < 1.0 and not out["promote"]
    assert w.store.count("verdicts") == before                 # silent: nothing was changed


def test_known_issue_lookup(stage3):
    hit = living.known_issue(stage3.store, stage3.cfg, "what was net revenue last quarter")
    assert hit["known_issue"] and hit["kind"] == "ai_wrong"
    assert not living.known_issue(stage3.store, stage3.cfg, "how many parking spaces do we have")["known_issue"]


def test_statistical_layer_separates_a_wrong_answer_from_a_team_that_disagrees():
    from core.stats import split_test                        # took the place of rules/statistical.py, which nothing called
    good = [(t, 1 if t != "c" else -1) for t in "abc" for _ in range(6)]         # a good answer: everyone approves except one team
    bad = [(t, -1 if i else 1) for t in "abc" for i in range(6)]                 # a bad answer: every team mostly objects
    assert split_test(good)["verdict"] == "split" and split_test(good)["down"] == ["c"]
    assert split_test(bad)["verdict"] != "split"


def test_a_known_pattern_is_closed_in_one_step_once_its_fix_has_shipped(make_world):
    w = make_world(reruns=True)
    _auto(w, "ontology_page")
    w.investigate()
    known = [c for c in w.store.select("cases") if (c["note"] or "").startswith("known pattern")]
    assert known
    for c in known:
        v = w.verdict(c["case_id"])
        assert v["rule"] == "known_pattern" and v["verdict"] == "ai_wrong"
        assert {f["type"] for f in w.store.select("fixes", {"case_id": c["case_id"]})} == {"reply"}      # no second fix is drafted
        assert not w.store.select("findings", {"case_id": c["case_id"], "agent": "hunter"})


def test_a_right_answer_to_a_question_that_used_to_go_wrong_is_looked_into(make_world):
    """Somebody complains about an answer that gave the certified figure, before the fix for that question had left. It is not one more
    of the same failure, and nobody may tell them that it was wrong."""
    w = make_world(reruns=True)
    _auto(w, "ontology_page")
    w.investigate()
    s, tried = w.store, 0
    for c in s.select("cases"):
        if not (c["note"] or "").startswith("known pattern"):
            continue
        turn, other = s.get("turns", c["turn_id"]), s.get("cases", c["related_cases"][0])
        assert pipeline.covering_case(s, c)["case_id"] == other["case_id"]
        run = s.select("reruns", {"case_id": other["case_id"], "pattern_key": c["pattern_key"], "judge": "fail"})[0]
        for figure in (f"{run['expected_value']:,}", f"{run['answer_value'] * 3:,}", "not available"):        # the certified one, another wrong one, none
            s.update("turns", {"turn_id": turn["turn_id"]}, {"answer": f"The figure was {figure}."})
            assert pipeline.covering_case(s, c) is None, figure
        s.update("turns", {"turn_id": turn["turn_id"]}, {"answer": turn["answer"], "status": "error"})
        assert pipeline.covering_case(s, c) is None        # it failed in another way
        s.update("turns", {"turn_id": turn["turn_id"]}, {"status": turn["status"]})
        tried += 1
    assert tried >= 3


def _known(make_world):
    w = make_world(reruns=True)
    _auto(w, "ontology_page")
    w.investigate()
    return w, [c for c in w.store.select("cases") if (c["note"] or "").startswith("known pattern")]


def _again_from_the_start(w, c):
    """The same case, looked into once more with an empty board."""
    for table in ("findings", "fixes", "verdicts"):
        w.store.delete(table, {"case_id": c["case_id"]})
    w.store.update("cases", {"case_id": c["case_id"]}, {"state": "investigate", "note": None, "related_cases": [], "cause": None, "sub_cause": None})
    pipeline.advance(w.store, w.cfg, w.platform, c["case_id"])
    return w.store.get("cases", c["case_id"]), w.verdict(c["case_id"])


def test_a_figure_that_was_wrong_for_one_person_can_be_right_for_the_next(make_world, monkeypatch):
    """"Last month" answered with the running month is wrong on the 31st. Two days later the same figure is the right answer to the same words.
    Only a check as of this person's own time tells, so a known fix settles nothing without one."""
    from dataclasses import replace
    w, known = _known(make_world)
    kind, tried = type(w.platform), 0
    real = kind.verify
    for c in known:
        turn = w.store.get("turns", c["turn_id"])
        said = w.store.select("findings", {"case_id": c["case_id"], "claim": "answer_incorrect"})[0]["value"]["answer_value"]
        monkeypatch.setattr(kind, "verify", lambda self, q, at=None, asked=None: replace(real(self, q, at, asked), value=said) if at == turn["time"] else real(self, q, at, asked))
        case, v = _again_from_the_start(w, c)
        claims = {f["claim"] for f in w.store.select("findings", {"case_id": c["case_id"]})}
        assert "answer_correct" in claims and "answer_incorrect" not in claims and not (case["note"] or "").startswith("known pattern")
        assert v["rule"] != "known_pattern" and v["verdict"] != "ai_wrong"
        assert not [f for f in w.store.select("fixes", {"case_id": c["case_id"]}) if "was wrong" in f["draft"]]
        tried += 1
    assert tried >= 3


def test_a_known_fix_settles_nothing_when_this_answer_could_not_be_checked(make_world, monkeypatch):
    from core.platform import Verified
    w, known = _known(make_world)
    kind, c = type(w.platform), known[0]
    assert _again_from_the_start(w, c)[1]["rule"] == "known_pattern"
    for why in ("no answer", "falls over", "stopped for costs", "suspended"):
        with monkeypatch.context() as m:
            if why == "suspended":
                w.store.upsert("agent_health", {"agent": "verifier", "state": "suspended", "strikes": 5, "runs": 1, "updated_at": util.iso()})
            elif why == "stopped for costs":
                m.setattr(controls, "halted", lambda store: True)
            else:
                m.setattr(kind, "verify", lambda *a, **k: Verified() if why == "no answer" else 1 / 0)
                m.setattr(kind, "recompute", lambda *a, **k: Verified())
            case, v = _again_from_the_start(w, c)
            assert v["rule"] != "known_pattern" and not (case["note"] or "").startswith("known pattern") and case["state"] == "review", why


def test_a_checker_that_is_away_puts_a_known_pattern_back_in_the_queue(make_world, monkeypatch):
    from core.platform import Unavailable
    w, known = _known(make_world)
    c = known[0]

    def away(*a, **k):
        raise Unavailable("verifier", "no answer")
    monkeypatch.setattr(type(w.platform), "verify", away)
    with pytest.raises(Unavailable):
        _again_from_the_start(w, c)
    assert w.store.get("cases", c["case_id"])["state"] == "investigate" and not w.store.count("verdicts", {"case_id": c["case_id"]})


def test_an_answer_that_failed_like_the_one_before_it_needs_no_figure_to_be_covered(make_world):
    w, known = _known(make_world)
    c = known[0]
    other = w.store.get("cases", c["related_cases"][0])
    for t in (c["turn_id"], other["turn_id"]):
        w.store.update("turns", {"turn_id": t}, {"status": "error", "error": "TIMEOUT"})
    w.store.delete("findings", {"case_id": c["case_id"]})
    assert pipeline.covering_case(w.store, w.store.get("cases", c["case_id"]))["case_id"] == other["case_id"]


def test_what_a_known_pattern_was_checked_against_is_not_taught(make_world):
    """Nobody looked at the tables behind that figure. The case it was taken over from taught its own, or held it back."""
    w, known = _known(make_world)
    w.store.delete("benchmark", {"state": "active"})
    for c in known:
        pipeline._learn(w.store, w.cfg, w.platform, c)
    assert known and not w.store.count("benchmark", {"state": "active"})


def test_only_the_very_figure_that_was_wrong_is_that_figure_again(make_world):
    """Rounding may differ. Three in a hundred is another figure, and may be the right one."""
    w, known = _known(make_world)
    c = known[0]
    other = w.store.get("cases", c["related_cases"][0])
    wrong = w.store.select("reruns", {"case_id": other["case_id"], "pattern_key": c["pattern_key"], "judge": "fail"})[0]["answer_value"]
    for r in w.store.select("reruns", {"case_id": other["case_id"], "pattern_key": c["pattern_key"], "judge": "fail"}):
        w.store.update("reruns", {"rerun_id": r["rerun_id"]}, {"answer_value": wrong})
    for off, same in ((1.0, True), (1.004, True), (1.01, False), (1.03, False), (1.06, False)):
        w.store.update("turns", {"turn_id": c["turn_id"]}, {"answer": f"The figure was {wrong * off:,.2f}."})
        assert (pipeline.covering_case(w.store, c) is not None) is same, off


def test_what_was_found_about_an_earlier_question_says_nothing_about_this_one(make_world):
    """A case opened again by somebody else's question, which a shipped fix covers, used to keep the figures of the first: the reply then
    quoted an answer this person never got."""
    w = make_world(reruns=True)
    _auto(w, "ontology_page")
    w.investigate()
    s, c = w.store, next(c for c in w.store.select("cases") if (c["note"] or "").startswith("known pattern"))
    s.delete("findings", {"case_id": c["case_id"]})
    old = {"case_id": c["case_id"], "agent": "verifier", "agent_version": "1", "confidence": 0.9, "cost": 0.0, "created_at": c["opened_at"]}
    s.insert("findings", [{**old, "finding_id": "fnd_old", "claim": "answer_incorrect", "value": {"answer_value": 5.0, "verified_value": 4.0}, "evidence": [{"table": "turns", "id": "turn_before"}]},
                          {**old, "finding_id": "fnd_region", "claim": "failure_region", "value": {"failed": 3}, "evidence": [{"table": "reruns", "id": c["case_id"]}]}])
    s.update("cases", {"case_id": c["case_id"]}, {"state": "investigate", "reopened": 1, "reopened_at": util.iso()})
    pipeline.advance(s, w.cfg, w.platform, c["case_id"])
    left = s.select("findings", {"case_id": c["case_id"]})
    assert left and not {"fnd_old", "fnd_region"} & {f["finding_id"] for f in left}
