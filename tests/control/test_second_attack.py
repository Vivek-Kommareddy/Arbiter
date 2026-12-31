"""What a second attacker did to the finished controls, one test each. Each of these fails on the code as it was then."""
import http.server
import json
import threading

import pytest

from control.people import A1, A2, APP, GOV, REV, REV2, WHY, waiting
from core import approvals, controls, duties, erasure, privacy, review, seal, truth, util
from core.log import activity, set_setting, setting
from core.store import SqliteStore
from intake import pipeline as intake

TINY = "a_small_subject"


def _on(world, on=True):
    set_setting(world.store, "features", {**(setting(world.store, "features", {}) or {}), "outbound": on}, "test")


def _decide(world, fix, decision="approved", who=APP, reason=WHY):
    fix = world.store.get("fixes", fix["fix_id"])
    return approvals.decide(world.store, world.base, world.platform, fix["fix_id"], who, decision, reason, approvals.digest(fix))


def _raw(store, sql, *params):
    """As somebody who writes the tables without going through Arbiter."""
    with store._lock:
        n = store._db.execute(sql, params).rowcount
        store._db.commit()
        return n


def _sent(store):
    return [a["subject"] for a in store.select("activity_log", {"action": "fix.sent"})]


def _verified(world):
    seal.seal(world.store, world.cfg, settle_minutes=-1)
    return seal.verify_audit(world.store, world.cfg)


def _small(store, case):
    """Make this the only case, and its asker the only person, of a subject."""
    store.update("turns_redacted", {"turn_id": case["turn_id"]}, {"domain": TINY})
    store.update("cases", {"case_id": case["case_id"]}, {"domain": TINY})
    store.__dict__.pop("_reached_floor", None)


# ---- who was told they were mistaken ----------------------------------------------------------------------------------
def test_a_small_groups_fix_is_on_no_list_once_it_is_decided(api):
    """The desk showed `sim:explanation:fix_…` and the approver's own words beside a verdict it withheld."""
    s, words = api.store, "The person misread it and the figure was right."
    _on(api.world)
    mistaken = s.select("cases", {"cause": "belief_wrong", "state": "review"})[0]["case_id"]
    review.review(s, api.world.base, api.world.platform, mistaken, REV, "confirmed", WHY)
    explained = waiting(s, case_id=mistaken)
    assert [f["type"] for f in explained] == ["explanation"]
    other = next(f for f in waiting(s) if f["type"] != "explanation" and f["case_id"] != explained[0]["case_id"])
    for f in (explained[0], other):
        _small(s, s.get("cases", f["case_id"]))
        assert api("POST", f"/fixes/{f['fix_id']}/decide", "approver", APP, {"decision": "approved", "reason": words, "digest": approvals.digest(s.get("fixes", f["fix_id"]))}).status_code == 200
        assert s.get("fixes", f["fix_id"])["handoff_ref"]
        row = s.get("fixes", f["fix_id"])
        told = [row["fix_id"], row["handoff_ref"], row["decision_token"], words]
        paths = ["/desk", "/audit?page_size=200", "/audit/export", "/ops", "/cases?page_size=200", f"/cases/{f['case_id']}", f"/cases/{f['case_id']}/investigation", "/board", "/overview", "/recalls",
                 "/learning", "/incidents", "/search?q=" + f["fix_id"]]
        for role in ("governance", "reviewer") + (() if waiting(s, case_id=f["case_id"]) else ("approver",)):
            for path in paths:
                text = api("GET", path, role).text
                assert not [t for t in told if t in text.replace('"q":"' + f["fix_id"], "")], (role, path, f["type"])
        case = api("GET", f"/cases/{f['case_id']}", "governance").json()
        assert case["withheld"] == privacy.SMALL and case["fixes"] == [] and case["case"]["state"] == "settled" and case["case"]["cause"] is None
    assert api("GET", "/desk", "governance").json()["some_withheld"] is True


def test_a_field_added_later_is_withheld_until_it_is_put_on_the_list(api):
    """The gate names what may be shown beside a withheld verdict. It used to name what may not."""
    s = api.store
    case = s.select("cases", {"cause": "belief_wrong", "planted": False})[0]
    _small(s, case)
    gate = privacy.Gate(s, {"roles": ["governance"]})
    row = {"case_id": case["case_id"], "question": "What was revenue?", "opened_at": "2026-06-01T00:00:00.000Z", "state": "learn", "a_new_field": "belief_wrong", "a_new_list": ["belief_wrong"],
           "a_new_part": {"cause": "belief_wrong"}, "nested": [{"fix_id": "fix_0", "watch_until": "2026"}]}
    out = gate.apply({"rows": [row]})["rows"][0]
    assert "belief_wrong" not in json.dumps(out) and "2026\"" not in json.dumps(out)
    assert (out["a_new_field"], out["a_new_list"], out["a_new_part"], out["state"], out["question"]) == (None, [], {}, "settled", "What was revenue?")


def test_a_verdict_stays_withheld_when_the_question_is_gone(world):
    """Erasing the one person of a small subject used to show everybody the verdict about them."""
    s = world.store
    seen = lambda case: privacy.Gate(s, {"roles": ["governance"]}).small(case["case_id"])       # noqa: E731
    erased, aged = s.select("cases", {"planted": False, "cause": ("in", ["belief_wrong", "ai_wrong"])}, order="opened_at asc")[:2]
    for case in (erased, aged):
        _small(s, case)
        assert seen(case)
    erasure.erase(s, world.cfg, s.get("turns_redacted", erased["turn_id"])["person_hash"], A1)
    s.delete("turns_redacted", {"domain": TINY})        # what retention does to the other one
    s.__dict__.pop("_reached_floor", None)
    assert seen(erased) and seen(aged)
    assert {erased["case_id"], aged["case_id"]} <= set(privacy.Gate(s, {"roles": ["governance"]}).closed_cases())


# ---- erasure after retention -------------------------------------------------------------------------------------------
def test_a_person_can_be_erased_after_their_question_is_past_retention(world):
    s = world.store
    case = next(c for c in s.select("cases", {"cause": "ai_wrong", "planted": False}) if s.count("fixes", {"case_id": c["case_id"]}))
    turn = s.get("turns", case["turn_id"])
    who, words = turn["person_hash"], s.get("turns_redacted", case["turn_id"])["question"]
    assert words in json.dumps(s.select("fixes", {"case_id": case["case_id"]}))
    for table in ("turns", "turns_redacted"):
        s.update(table, {"person_hash": who}, {"time": util.ago(days=91)})
    s.update("cases", {"case_id": case["case_id"]}, {"state": "learn", "opened_at": util.ago(days=91)})
    intake.retention(s, world.cfg)
    assert not s.count("turns", {"person_hash": who}) and not s.count("turns_redacted", {"person_hash": who})
    assert duties._complained(s, case["case_id"], "x", world.cfg) is False
    out = erasure.erase(s, world.cfg, who, A1)
    after = s.get("cases", case["case_id"])
    assert out["cases"] >= 1 and after["pattern_key"] is None and after["search"] is None
    assert {f["draft"] for f in s.select("fixes", {"case_id": case["case_id"]})} == {erasure.GONE}
    for table in ("fixes", "precedents", "benchmark", "recalls", "staff_notes", "eval_set", "verdicts"):
        assert words not in json.dumps(s.select(table)) and who not in json.dumps(s.select(table)), table
    assert erasure.erase(s, world.cfg, who, A1)["removed"] == {} and setting(s, "privacy.erasing") in (None, {})


def test_erasure_says_how_many_cases_nobody_can_place(world):
    s = world.store
    case = s.select("cases", {"planted": False}, limit=1)[0]
    s.delete("staff_notes", {"subject": case["case_id"]})           # opened before cases kept whose question it was
    s.delete("turns_redacted", {"turn_id": case["turn_id"]})
    assert erasure.erase(s, world.cfg, "p_ffffffffffffffff", A1)["cases_nobody_can_place"] == 1


def test_nobody_judges_their_own_complaint_after_retention_either(world):
    s = world.store
    case = s.select("cases", {"planted": False}, limit=1)[0]
    turn = {"turn_id": "turn_of_staff", "person_hash": privacy.hash_person(REV, world.base), "question": "What was revenue?", "pattern_key": "revenue", "time": util.iso()}
    s.insert("turns_redacted", turn)
    activity(s, "intake", "case.joined", case["case_id"], {"turn_id": "turn_of_staff"})
    s.delete("turns_redacted", {"turn_id": "turn_of_staff"})
    assert "complaint" in duties.conflict(s, "case.review", case["case_id"], REV, world.base)
    assert duties.conflict(s, "case.review", case["case_id"], REV2, world.base) is None


def test_erasure_takes_the_notice_of_an_answer_that_no_case_took_in(world):
    """Kills the change that leaves out `recalls` by person."""
    s = world.store
    s.insert("recalls", {"recall_id": "rcl_x", "case_id": "case_elsewhere", "turn_id": "turn_long_gone", "person_hash": "p_00000000000000aa", "state": "notified", "wrong_value": 5.0, "created_at": util.iso()})
    assert erasure.erase(s, world.cfg, "p_00000000000000aa", A1)["removed"] == {"recalls": 1} and s.get("recalls", "rcl_x") is None


# ---- an approval is for one verdict --------------------------------------------------------------------------------------
def _reply_held(world):
    """A fix that can be undone is sent, and the reply that announces it is approved and held by the stop switch."""
    s = world.store
    _on(world)
    from core import pipeline
    for fix in waiting(s):
        if approvals.type_policy(world.cfg, fix["type"]).get("undoable"):
            _decide(world, fix)
            pipeline.carry_on(s, world.base, world.platform, fix["case_id"])
            for reply in waiting(s, case_id=fix["case_id"], type="reply"):
                controls.set_stop(s, True, A1, "an incident is under way")
                assert _decide(world, reply)["state"] == "approved"
                return s.get("fixes", fix["fix_id"]), reply
    pytest.fail("no reply is waiting behind a fix that was sent")


def test_a_reply_does_not_leave_after_its_fix_was_rolled_back(world):
    s = world.store
    fix, reply = _reply_held(world)
    approvals.rollback(s, world.base, world.platform, fix["fix_id"], A2, "It broke other answers at the target.")
    assert s.get("fixes", reply["fix_id"])["state"] == "rejected" and s.count("activity_log", {"action": "fix.withdrawn", "subject": reply["fix_id"]}) == 1
    controls.set_stop(s, False, A1)
    approvals.release_held(s, world.base, world.platform)
    assert reply["fix_id"] not in _sent(s)


def test_a_reply_that_a_rollback_missed_is_found_when_it_would_leave(world):
    """The same, with the rollback written by a release that did not withdraw anything."""
    s = world.store
    fix, reply = _reply_held(world)
    s.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "reverted"})
    controls.set_stop(s, False, A1)
    approvals.release_held(s, world.base, world.platform)
    now = s.get("fixes", reply["fix_id"])
    assert now["state"] == "rejected" and "rolled back" in now["reason"] and reply["fix_id"] not in _sent(s)


@pytest.mark.parametrize("how", ["second look", "a review elsewhere"])
def test_what_was_approved_under_one_verdict_does_not_leave_under_another(world, how):
    s = world.store
    fix = next(f for f in waiting(s) if s.get("cases", f["case_id"])["cause"] == "ai_wrong")
    _decide(world, fix)
    assert s.get("fixes", fix["fix_id"])["state"] == "approved"
    if how == "second look":
        review.second_look(s, world.base, fix["case_id"], REV2, False, WHY, "belief_wrong")
    else:
        s.update("verdicts", {"case_id": fix["case_id"], "superseded": False}, {"verdict": "belief_wrong", "sub_cause": None})
    _on(world)
    approvals.release_held(s, world.base, world.platform)
    now = s.get("fixes", fix["fix_id"])
    assert now["state"] == "rejected" and now["reason"].startswith("withdrawn: ") and not s.count("activity_log", {"action": "fix.sent", "subject": fix["fix_id"]})


def test_a_record_made_later_names_the_verdict_of_that_moment(world):
    """The approvals row was lost and the verdict corrected since: the row that is made up for must not hide that."""
    s = world.store
    fix = next(f for f in waiting(s) if s.get("cases", f["case_id"])["cause"] == "ai_wrong")
    _decide(world, fix)
    _raw(s, "DELETE FROM approvals")
    s.update("verdicts", {"case_id": fix["case_id"], "superseded": False}, {"verdict": "belief_wrong", "sub_cause": None})
    _on(world)
    approvals.release_held(s, world.base, world.platform)
    assert s.get("fixes", fix["fix_id"])["state"] == "rejected" and not _sent(s) and s.select("approvals")[0]["shown"]["verdict"] == "ai_wrong"


def _notice_held(world):
    s = world.store
    case = next(c for c in s.select("cases", {"cause": "ai_wrong", "planted": False}) if approvals.current_verdict(s, c["case_id"]))
    s.insert("recalls", {"recall_id": "rcl_held", "case_id": case["case_id"], "turn_id": "turn_of_a_user", "person_hash": "p_00000000000000bb", "impact_tier": 3, "state": "awaiting_signoff",
                         "wrong_value": 5.0, "corrected_value": 6.0, "created_at": util.iso()})
    s.insert("fixes", {"fix_id": "fix_notice", "case_id": case["case_id"], "type": "recall_notice", "target": "A person who used the answer", "title": "Recall notice", "draft": "An answer you received was wrong.",
                       "state": "drafted", "undo": {"recall_id": "rcl_held"}, "created_at": util.iso()})
    approvals.submit(s, world.base, world.platform, "fix_notice")
    assert _decide(world, {"fix_id": "fix_notice"})["state"] == "approved"
    return case["case_id"]


def test_a_notice_that_an_answer_was_wrong_is_withdrawn_when_it_was_right(world):
    s = world.store
    review.second_look(s, world.base, _notice_held(world), REV2, False, WHY, "belief_wrong")
    _on(world)
    approvals.release_held(s, world.base, world.platform)
    assert s.get("fixes", "fix_notice")["state"] == "rejected" and s.get("recalls", "rcl_held")["state"] == "withdrawn" and "fix_notice" not in _sent(s)


def test_a_notice_whose_cause_was_corrected_is_read_again_and_not_lost(world):
    """The answer was still wrong, so the person must still hear of it; the notice names a cause, so somebody reads it first."""
    s = world.store
    review.second_look(s, world.base, _notice_held(world), REV2, False, WHY, "data_wrong")
    _on(world)
    approvals.release_held(s, world.base, world.platform)
    assert s.get("fixes", "fix_notice")["state"] == "awaiting_approval" and s.get("recalls", "rcl_held")["state"] == "awaiting_signoff"
    assert _decide(world, {"fix_id": "fix_notice"})["state"] == "handed_off" and s.get("recalls", "rcl_held")["state"] == "notified"


@pytest.mark.parametrize("ftype", ["reply", "explanation", "recall_notice"])
def test_what_is_no_longer_true_does_not_leave(world, monkeypatch, ftype):
    """Kills the change that ignores the answer of `core.truth.check`."""
    s = world.store
    if ftype == "recall_notice":
        _notice_held(world)
        fix = s.get("fixes", "fix_notice")
    else:
        fix = next((f for f in waiting(s, type=ftype)), None)
        if fix is None:
            fix = waiting(s)[0]
            s.update("fixes", {"fix_id": fix["fix_id"]}, {"type": ftype})
        _decide(world, fix)
    monkeypatch.setattr(truth, "check", lambda text, facts: False)
    _on(world)
    approvals.release_held(s, world.base, world.platform)
    assert s.get("fixes", fix["fix_id"])["state"] == "awaiting_approval" and fix["fix_id"] not in _sent(s)


def test_safe_mode_holds_an_approved_fix(world):
    s, fix = world.store, waiting(world.store)[0]
    _on(world)
    controls.set_safe_mode(s, True, "pulse", "a dependency is broken")
    assert _decide(world, fix)["state"] == "approved" and not _sent(s)
    controls.set_safe_mode(s, False, "pulse")
    approvals.release_held(s, world.base, world.platform)
    assert _sent(s) == [fix["fix_id"]]


# ---- the log and the approvals table agree --------------------------------------------------------------------------------
def test_a_forged_approval_sends_nothing_and_is_found(world):
    s, f = world.store, waiting(world.store)[0]
    _raw(s, "INSERT INTO approvals (approval_id, fix_id, case_id, decision, mode, approver, reason, time, digest) VALUES ('apr_forged', ?, ?, 'approved', 'manual', 'boss@example.invalid', 'read and fine', ?, ?)",
         f["fix_id"], f["case_id"], util.iso(), approvals.digest(f))
    _raw(s, "UPDATE fixes SET state = 'approved', approver = 'boss@example.invalid', decision_token = 'apr_forged', digest = ?, mode = 'manual' WHERE fix_id = ?", approvals.digest(f), f["fix_id"])
    _on(world)
    approvals.release_held(s, world.base, world.platform)
    assert not _sent(s) and s.get("fixes", f["fix_id"])["state"] == "awaiting_approval"
    out = _verified(world)
    assert not out["ok"] and [(p["what"], p["where"]) for p in out["decisions"]["problems"]] == [("decision_not_logged", "apr_forged")]


def test_a_send_that_nobody_approved_is_found(world):
    s, f = world.store, waiting(world.store)[0]
    _decide(world, waiting(s)[1])           # there is a first decision, so what comes after must have one too
    activity(s, "outbound", "fix.sent", f["fix_id"], {"ref": "x", "undo": {}, "token": "send_x", "digest": approvals.digest(f), "approval_id": "apr_none"})
    assert [p["what"] for p in _verified(world)["decisions"]["problems"]] == ["sent_without_approval"]


@pytest.mark.parametrize("fails", ["fix.deciding", "approvals", "fix.approved"])
def test_a_decision_cut_off_by_a_failed_write_is_in_the_log_all_the_same(world, monkeypatch, fails):
    s, f, real, n = world.store, waiting(world.store)[0], world.store.insert, [0]
    _on(world)

    def boom(table, rows):
        first = rows[0] if isinstance(rows, list) else rows
        if not n[0] and (table == fails or (table == "activity_log" and first.get("action") == fails)):
            n[0] = 1
            raise OSError("the store went away")
        return real(table, rows)
    absent = s.insert_absent
    monkeypatch.setattr(s, "insert", boom)
    monkeypatch.setattr(s, "insert_absent", lambda table, rows: boom(table, rows) if table == fails and not n[0] else absent(table, rows))
    with pytest.raises(OSError):
        _decide(world, f)
    assert n[0] == 1
    for a in s.select("activity_log", {"action": approvals.DECIDING}):          # a few minutes later
        _raw(s, "UPDATE activity_log SET time = ? WHERE activity_id = ?", util.ago(hours=0.1), a["activity_id"])
    approvals.release_held(s, world.base, world.platform)
    actions = [a["action"] for a in s.select("activity_log", {"subject": f["fix_id"]}, order="time asc")]
    if fails == "fix.deciding":             # nothing was decided, so there is nothing to show
        assert s.get("fixes", f["fix_id"])["state"] == "awaiting_approval" and not s.count("approvals")
    else:
        assert "fix.approved" in actions and "fix.sent" in actions and s.count("approvals", {"fix_id": f["fix_id"]}) == 1
        assert s.select("approvals", {"fix_id": f["fix_id"]})[0]["approver"] == APP
    assert _verified(world)["ok"]


@pytest.mark.parametrize("column,value", [("reason", "somebody else's words"), ("time", "2020-01-01T00:00:00.000Z"), ("case_id", "case_other"), ("policy", "{}"), ("shown", "{}"), ("mode", "auto"), ("opened", "[]")])
def test_no_column_of_a_decision_can_be_changed_unseen(world, column, value):
    s = world.store
    _decide(world, waiting(s)[0])
    assert _verified(world)["ok"]
    token = s.select("approvals")[0]["approval_id"]
    assert _raw(s, f"UPDATE approvals SET {column} = ? WHERE approval_id = ?", value, token) == 1
    assert [(p["what"], p["where"]) for p in seal.verify_audit(s, world.cfg)["decisions"]["problems"]] == [("decision_changed", token)]


def test_somebody_who_came_second_leaves_no_decision(world):
    s, f = world.store, waiting(world.store)[0]
    s.update("fixes", {"fix_id": f["fix_id"]}, {"title": "Changed while it was being read"})
    assert approvals._settle(s, f, "approved", "manual", APP, WHY) is False
    assert [a["action"] for a in s.select("activity_log", {"subject": f["fix_id"], "actor": APP}, order="time asc, activity_id asc")].count(approvals.NOT_DECIDED) == 1
    assert _verified(world)["ok"] and not s.count("approvals")


# ---- seals ------------------------------------------------------------------------------------------------------------------
def test_seals_that_were_removed_are_missed_by_the_folder_of_heads(world, tmp_path, monkeypatch):
    """Newest seals or all of them, with the rows left in place and one of them changed: a new seal used to vouch for it."""
    s, folder = world.store, tmp_path / "heads"
    monkeypatch.setenv(seal.HEADS_ENV, str(folder))
    _decide(world, waiting(s)[0])
    assert seal.seal(s, world.cfg, settle_minutes=-1, rows_per_seal=100)["head_kept_outside"] is True
    activity(s, "somebody", "a.later.entry", "", {})
    seal.seal(s, world.cfg, settle_minutes=-1)
    assert len(list(folder.iterdir())) == 2 and seal.verify_audit(s, world.cfg)["ok"]
    seal.seal(s, world.cfg, settle_minutes=-1)
    assert len(list(folder.iterdir())) == 2             # nothing new, nothing kept twice
    blob, chain = s._db.serialize(), seal._chain(s)
    for keep in (len(chain) - 1, 1, 0):
        t = SqliteStore(":memory:")
        t._db.deserialize(blob)
        for x in chain[keep:]:
            _raw(t, "DELETE FROM seals WHERE seal_id = ?", x["seal_id"])
        _raw(t, "UPDATE activity_log SET actor = 'somebody.else' WHERE action = 'fix.approved'")
        with pytest.raises(RuntimeError, match="no longer in the chain"):
            seal.seal(t, world.cfg, settle_minutes=-1)
        assert "seals_removed" in {p["what"] for p in seal.verify_audit(t, world.cfg)["problems"]}, keep


def test_without_the_folder_the_result_says_what_it_cannot_show(world, monkeypatch):
    monkeypatch.delenv(seal.HEADS_ENV, raising=False)
    out = _verified(world)
    assert out["ok"] and out["head_kept_outside"] is False and seal.HEADS_ENV in out["covers"]


# ---- a send in doubt ----------------------------------------------------------------------------------------------------------
class Target:
    """A receiver that takes the first delivery, drops the connection before it answers, and says `code` to every other one."""

    def __init__(self, code):
        me = self
        self.got = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                me.got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["fix"])
                if len(me.got) == 1:
                    self.close_connection = True
                    self.connection.close()
                    return
                self.send_response(code)
                self.end_headers()

            def log_message(self, *a):
                pass
        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/x"


@pytest.mark.parametrize("code", [503, 429, 409, 400])
def test_a_refusal_after_a_delivery_is_not_taken_for_no_delivery(world, monkeypatch, code):
    """Three rounds of the real connector's own two tries made six deliveries of one fix."""
    import inspect

    from core.databricks_platform import DatabricksPlatform
    s, target = world.store, Target(code)
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    real = object.__new__(DatabricksPlatform)
    real.cfg, real.store = world.cfg, s
    once = {"resend": False} if "resend" in inspect.signature(real._send).parameters else {}       # how `send` itself asks for it
    monkeypatch.setattr(real, "send", lambda fix, case: {"ref": str(real._send(target.url, json.dumps({"fix": fix["fix_id"]}).encode(), {"Content-Type": "application/json"}, "POST", 30, tries=2, **once)),
                                                         "undo": {}}, raising=False)
    _on(world)
    fix = waiting(s)[0]
    try:
        approvals.decide(s, world.base, real, fix["fix_id"], APP, "approved", WHY, approvals.digest(fix))
        for _ in range(4):
            approvals.release_held(s, world.base, real)
    finally:
        target.server.shutdown()
        target.server.server_close()
    assert s.get("fixes", fix["fix_id"])["state"] == "check_at_target" and len(target.got) <= 2       # the connector's own tries, and none after them


def _error(name, text="", **more):
    exc = type(name, (Exception,), {})(text)
    for k, v in more.items():
        setattr(exc, k, v)
    return exc


@pytest.mark.parametrize("exc,sure", [(_error("Unavailable", "HTTP 503"), False), (_error("Unavailable", "HTTP 429"), False), (_error("HTTPError", "Bad Request", code=400), False),
                                      (_error("NotConfigured", "connector: HTTP 409"), False), (_error("Unavailable", "connector: TimeoutError", maybe_applied=True), False), (TimeoutError(), False),
                                      (_error("NotConfigured", "no connector address"), True), (ConnectionRefusedError(), True), (_error("Unavailable", "HTTP 429", maybe_applied=False), True)])
def test_only_what_certainly_did_not_arrive_is_sent_again_by_itself(exc, sure):
    assert approvals._never_arrived(exc) is sure


# ---- a written reason is one's own ---------------------------------------------------------------------------------------------
def test_a_notes_id_is_nobodys_written_reason(api):
    s = api.store
    first, second = waiting(s)[:2]
    _decide(api.world, first, "rejected", reason="I compared it with the ledger and it is wrong.")
    note = s.get("fixes", first["fix_id"])["reason"]
    for typed in (note, "note_000000000000", f" {note} . "):
        r = api("POST", f"/fixes/{second['fix_id']}/decide", "approver", APP, {"decision": "approved", "reason": typed, "digest": approvals.digest(second)})
        assert r.status_code == 400 and "written reason" in r.json()["detail"], typed
    assert api("POST", "/admin/privacy/hold", "governance", GOV, {"on": True, "reason": note}).status_code == 400
    assert api("POST", "/ops/stop", "reviewer", REV, {"on": True, "reason": note}).status_code == 200           # pressing stop never fails
    pressed = setting(s, "stop_switch")["reason"]
    assert pressed != note and s.get("staff_notes", pressed)["author"] == REV and s.get("staff_notes", pressed)["text"] == note
    with pytest.raises(ValueError):
        duties.decide_request(s, api("POST", "/ops/stop", "admin", A1, {"on": False, "reason": WHY}).json()["request_id"], A2, True, note, api.world.base)


# ---- mutations that no test noticed ---------------------------------------------------------------------------------------------
def test_a_request_nobody_decided_in_a_week_is_void(world):
    s = world.store
    out = duties.request(s, "features", "", {"flags": {"outbound": True}}, A1, WHY, world.base)
    s.update("change_requests", {"request_id": out["request_id"]}, {"expires_at": util.ago(hours=1)})
    with pytest.raises(duties.Moved, match="expired"):
        duties.decide_request(s, out["request_id"], A2, True, WHY, world.base)
    assert s.get("change_requests", out["request_id"])["state"] == "expired" and not world.cfg.flag("outbound")


@pytest.mark.parametrize("others", [[], ["case_of_somebody_else"]])
def test_a_corrected_verdict_retires_the_precedent_it_alone_bore_out(world, others):
    from rules import precedents
    s = world.store
    case = s.get("cases", waiting(s)[0]["case_id"])
    pid = precedents.record(s, case, approvals.current_verdict(s, case["case_id"]), "what was decided", actor="test")
    s.update("precedents", {"precedent_id": pid}, {"cases": [case["case_id"], *others]})
    review.second_look(s, world.base, case["case_id"], REV2, False, WHY, "org_disagrees" if case["cause"] != "org_disagrees" else "belief_wrong")
    now = s.get("precedents", pid)
    assert (now["state"], now["cases"]) == (("active", others) if others else ("retired", now["cases"])) and (others or now["state"] == "retired")
