"""The parts on their own: the store's retries, the queue's order and budget, steps written down before they are
taken, the reconciler, the log of failures, and the jobs. Each test names the review finding it holds shut, if any."""
import json
import logging
import re
import sys
import types
from datetime import timedelta
from pathlib import Path

import pytest
import yaml

from board import cases
from core import approvals, breaker, health, incidents, intents, obs, pipeline, queue, reconcile, util
from core.platform import Unavailable
from core.store import DatabricksStore, StoreError, StoreUnavailable
from intake import pipeline as intake
from jobs import run as jobs
from tests.reliability import harness as H

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def one(board):
    """One case that goes all the way to a fix with recalls, on a store that can fail."""
    path, expected = board
    with H.clock():
        store = H.copy_of(path)
        yield store, H.one_case(store, expected, "D1"), H.platform_for(store)


# ---- the store ------------------------------------------------------------------------------------------------------

class RequestError(Exception):
    pass


class OperationalError(Exception):
    pass


class MaxRetryDurationError(OperationalError):
    """Named and derived as in the SQL connector."""


class ServerOperationError(Exception):
    pass


def _databricks(replies):
    """A DatabricksStore whose connection gives these replies in turn: an exception to raise, or rows."""
    s = DatabricksStore.__new__(DatabricksStore)
    import threading
    s.catalog, s.schemas, s._lock, s._conn, s.sent = "c", {"analytics": "a", "restricted": "r"}, threading.RLock(), None, []

    class Cursor:
        description = None

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, params):
            s.sent.append(sql)
            reply = replies.pop(0) if replies else []
            if isinstance(reply, Exception):
                raise reply
            self.rows = reply
            self.description = [(k,) for k in reply[0]] if reply else None

        def fetchall(self):
            return [tuple(r.values()) for r in self.rows]

    s._connect = lambda: types.SimpleNamespace(cursor=Cursor)
    s.WAITS = (0, 0)
    return s


@pytest.mark.parametrize("error", [MaxRetryDurationError("SELECT secret"), TimeoutError(), ConnectionResetError(), OperationalError("session closed")])
def test_a_lost_connection_is_store_unavailable_and_never_quotes_the_statement(error):
    s = _databricks([error] * 3)
    with pytest.raises(StoreUnavailable) as exc:
        s.update("cases", {"case_id": "c1"}, {"note": "x"})
    assert exc.value.maybe_applied and len(s.sent) == 3 and "secret" not in str(exc.value)
    s = _databricks([error, [{"n": 2}]])
    assert s.count("cases") == 2, "a read is asked again"


def test_a_statement_the_warehouse_refuses_is_not_an_outage():
    s = _databricks([ServerOperationError("[TABLE_OR_VIEW_NOT_FOUND]")])
    with pytest.raises(ServerOperationError):
        s.select("cases")
    assert len(s.sent) == 1


def test_an_insert_whose_reply_was_lost_is_sent_again_only_if_absent():
    s = _databricks([MaxRetryDurationError()])
    s.insert("alerts", {"alert_id": "a1", "kind": "k"})
    assert s.sent[0].startswith("INSERT INTO") and s.sent[1].startswith("MERGE INTO") and "WHEN MATCHED" not in s.sent[1]


def test_replacing_rows_never_leaves_a_moment_without_them():
    s = _databricks([])
    s.upsert_many("signals", [{"turn_id": "t1", "thumb": "down"}, {"turn_id": "t2"}, {"turn_id": "t1", "thumb": "up"}])
    assert len(s.sent) == 1 and s.sent[0].startswith("MERGE INTO") and s.sent[0].count("SELECT") <= 3


def test_a_claim_whose_reply_is_lost_is_settled_by_its_token(store):
    """Applied or not, the caller learns the truth, and a claim that did not land is made again."""
    store.WAITS = (0, 0)
    store.insert("breakers", [{"dependency": d, "state": "closed"} for d in ("a", "b")])
    real = store._write
    for dep, landed in (("a", True), ("b", False)):
        first = [1]

        def write(sql, params, landed=landed):
            if first:
                first.pop()
                if landed:
                    real(sql, params)
                raise StoreUnavailable("lost", maybe_applied=True)
            return real(sql, params)
        store._write = write
        assert store.claim("breakers", {"dependency": dep, "state": "closed"}, {"state": "open"}, "reason") is True
    store._write = real
    assert store.count("breakers", {"state": "open"}) == 2


@pytest.mark.parametrize("call", [
    lambda s: s.claim("breakers", {"dependency": "a", "state": "closed"}, {"state": "open"}, "reason"),
    lambda s: s.update_setting("k", lambda v: (v or 0) + 1, "test") == 1,
    lambda s: s.update_setting("old", lambda v: v + 1, "test") == 2,
    lambda s: s.update("breakers", {"dependency": "a"}, {"state": "open"}) == 1])
def test_a_statement_that_was_never_sent_is_sent_now(store, call):
    """The connection is refused before anything leaves. Two refusals are waited out; three are an outage."""
    store.WAITS = (0, 0)
    store.insert("breakers", {"dependency": "a", "state": "closed"})
    store.update_setting("old", lambda _: 1, "test")
    real, left = store._write, []

    def write(sql, params):
        if left:
            left.pop()
            raise StoreUnavailable("refused", maybe_applied=False)
        return real(sql, params)
    store._write = write
    left[:] = [1] * 9
    with pytest.raises(StoreUnavailable) as exc:
        call(store)
    assert not exc.value.maybe_applied and len(left) >= 5, "it gives up after a few tries"
    left[:] = [1] * 2
    assert call(store) is True


def _calls_made(store):
    return store.count("reruns"), round(store.total("spend", "amount"), 4)


def test_records_of_calls_wait_for_the_next_write_and_none_is_lost(store):
    """A row about a call goes out before anything else is written, and before either table is read."""
    store.WAITS = (0, 0)
    row = lambda i: {"rerun_id": f"r{i}", "case_id": "c", "created_at": util.iso()}  # noqa: E731
    pay = lambda i: {"spend_id": f"s{i}", "day": "2026-01-01", "amount": 0.5, "time": util.iso()}  # noqa: E731
    raw = lambda t: store._run(f"SELECT COUNT(*) AS n FROM {t}", [])[0]["n"]  # noqa: E731
    with store.gathering():
        n = store.statements
        for i in range(5):
            store.insert("reruns", [row(i)])
            store.insert("spend", pay(i))
        assert store.statements == n and raw("reruns") == 0
        store.update_setting("k", lambda _: 1, "test")
        assert raw("reruns") == raw("spend") == 5
        store.insert("spend", pay(5))
        assert store.total("spend", "amount") == 3.0
        store.insert("reruns", [row(5)])
        assert len(store.select("reruns", {"case_id": "c"})) == 6
        for i in range(6, 6 + store.GATHER):
            store.insert("reruns", [row(i)])
        assert raw("reruns") == 6 + store.GATHER, "no more than this many ever wait"
        store.insert("spend", pay(6))
    assert raw("spend") == 7
    with pytest.raises(KeyError), store.gathering():
        store.insert("spend", pay(7))
        raise KeyError("a step that breaks")
    assert raw("spend") == 8, "what was paid is on record all the same"
    store.insert("spend", pay(8))
    assert raw("spend") == 9, "outside, nothing waits"


@pytest.mark.parametrize("landed", [False, True])
def test_records_of_calls_that_could_not_be_sent_go_with_the_next(store, landed):
    store.WAITS = (0, 0)
    real, away = store._run, [True]

    def run(sql, params):
        if away and sql.startswith("INSERT"):
            if landed and sql.startswith("INSERT INTO"):
                real(sql, params)
            raise StoreUnavailable("injected", maybe_applied=landed)
        return real(sql, params)
    store._run = run
    for _ in range(2):          # two cases in a row, both during the outage
        with pytest.raises(StoreUnavailable), store.gathering():
            store.insert("reruns", [{"rerun_id": util.new_id("rr"), "created_at": util.iso()}])
            store.insert("spend", {"spend_id": util.new_id("sp"), "day": "d", "amount": 1.0, "time": util.iso()})
            store.insert("alerts", {"alert_id": "a", "kind": "k"})
    away.clear()
    with store.gathering():
        store.insert("spend", {"spend_id": "last", "day": "d", "amount": 1.0, "time": util.iso()})
    assert _calls_made(store) == (2, 3.0)


def test_a_copy_name_cannot_carry_sql(store):
    for bad in ("x; DROP TABLE cases", "", "a b", "../../x", "B1"):
        with pytest.raises(StoreError):
            store._copy(bad, "cases")


# ---- the queue ------------------------------------------------------------------------------------------------------

def test_one_read_that_fails_does_not_end_the_run(board):
    """reliability-1: one failed read inside `claim` ended the whole run with 43 cases left in the queue."""
    path, _ = board
    with H.clock():
        store = H.copy_of(path)
        real, hits = store._run, []

        def run(sql, params):
            if sql.startswith("SELECT") and " FROM work " in sql and "ORDER BY" in sql and len(hits) < 4:
                hits.append(1)
                raise StoreUnavailable("injected")
            return real(sql, params)
        store._run = run
        out = pipeline.run(store, H.BASE, H.platform_for(store))
        assert len(hits) == 4 and store.count("work", {"state": "queued"}) == 0 and sum(out.values()) >= 46 and "store_away" not in out


def test_a_fix_that_cannot_be_released_does_not_stop_the_cases(one, monkeypatch):
    store, case, platform = one
    monkeypatch.setattr(approvals, "release_held", lambda *a: 1 / 0)
    out = pipeline.run(store, H.BASE, platform)
    assert out["trouble"] == 1 and store.get("cases", case)["state"] == "prove"
    said = store.select("activity_log", {"action": "pipeline.run"}, order="time desc", limit=1)[0]["detail"]["trouble"]
    assert re.fullmatch(r"err_[a-z0-9]+", said["release"])


def test_a_worker_stops_starting_cases_when_its_time_is_up(board, monkeypatch):
    path, _ = board
    with H.clock():
        store, now = H.copy_of(path), [1000.0]
        monkeypatch.setattr(queue.time, "time", lambda: now[0])
        queue.fill(store, pipeline.STEPS)

        def slow(item):
            now[0] += 100
            return "review", ""
        assert queue.drain(store, H.BASE, None, slow, seconds=450) == {"review": 5}
        assert store.count("work", {"state": "leased"}) == 0


def test_waiting_raises_a_case_and_never_reorders_two_that_wait(store):
    """reliability-9: a case of low priority was never worked while more important ones kept arriving."""
    with H.clock():
        store.insert("work", queue._row("advance", "small", 0.8))
        H.later(60)
        store.insert("work", queue._row("advance", "big", 2.4))
        store.insert("work", queue._row("advance", "bigger", 9.0))
        first = [w["subject"] for w in queue.ready(store, 10)]
        assert first == ["bigger", "big", "small"]
        H.later(600)
        assert [w["subject"] for w in queue.ready(store, 10)] == first
        store.insert("work", queue._row("advance", "new", 9.0))
        assert [w["subject"] for w in queue.ready(store, 10)][-1] == "new", "ten hours outweigh the most important newcomer"
        store.insert("work", [queue._row("advance", f"n{i}", 9.0) for i in range(30)])
        assert queue.ready(store, 3)[0]["subject"] == "bigger" and len(queue.ready(store, 3)) == 3


def test_a_worker_that_lost_the_store_hands_its_case_back(one):
    """The lease does not have to run out, and the attempt does not count."""
    store, case, platform = one
    queue.fill(store, pipeline.STEPS)
    pauses = []

    def pause(seconds):
        pauses.append(seconds)
        store.down = False
    queue._pause = pause

    def handler(item):
        store.armed = store.down = True
        store.select("cases")
    out = queue.work(store, H.BASE, platform, handler, limit=2)
    row = store.get("work", queue.work_id("advance", case))
    assert out == {"postponed": 1} and pauses and row["state"] == "queued" and row["attempts"] == 0 and row["not_before"]
    assert [r["result"] for r in store.select("work_runs")] == ["postponed"]


def test_a_store_that_stays_away_ends_the_run_and_says_so(one):
    store, _, platform = one
    queue.fill(store, pipeline.STEPS)

    def handler(item):
        store.armed = store.down = True
        store.select("cases")
    assert queue.work(store, H.BASE, platform, handler, limit=2) == {"postponed": 1, "store_away": 1, "left_leased": 1}
    store.armed = store.down = False
    H.later(31)
    assert queue.reap(store, H.BASE) == 1 and store.select("work")[0]["attempts"] == 1, "known limit: this looks like a worker that died"


@pytest.mark.parametrize("table", ["work", "activity_log", "alerts"])
def test_a_case_is_never_set_aside_in_silence(one, monkeypatch, table):
    """The last attempt fails and so does one write of what follows, for good. The next run finishes it: one entry, one alert."""
    store, case, platform = one
    queue.fill(store, pipeline.STEPS)
    store.update("work", {"subject": case}, {"attempts": 3})
    real, away = store._run, []

    def run(sql, params):
        if away and sql.lstrip()[:6].upper() in ("INSERT", "UPDATE") and f" {table} " in sql:
            raise StoreUnavailable("injected", maybe_applied=False)
        return real(sql, params)
    store._run = run

    def handler(item):
        away.append(1)
        raise ValueError("it breaks every time")
    try:
        queue.drain(store, H.BASE, platform, handler, 1, 10)
    except StoreUnavailable:
        pass
    assert away and not store.count("alerts")
    away.clear()
    H.later(6)
    monkeypatch.setattr(pipeline, "_handle", lambda *a: (_ for _ in ()).throw(AssertionError("a case that was set aside is not worked")))
    pipeline.run(store, H.BASE, platform)
    assert store.select("work", {"subject": case})[0]["state"] == "dead"
    assert store.count("alerts", {"kind": "work_dead"}) == 1 and store.count("activity_log", {"action": "work.dead"}) == 1


def test_a_lease_that_was_lost_sets_nothing_aside(one):
    store, case, _ = one
    queue.fill(store, pipeline.STEPS)
    store.update("work", {"subject": case}, {"attempts": 3})
    item = queue.claim(store, H.BASE, "w")[0]
    store.update("work", {"work_id": item["work_id"]}, {"lease_owner": "another"})
    assert queue.fail(store, H.BASE, item, "ValueError", 0.0) == "lost"
    assert store.get("work", item["work_id"])["state"] == "leased" and not store.count("alerts") and not store.count("activity_log", {"action": "work.dead"})


def test_what_waited_is_released_without_the_reconciler(one):
    store, case, platform = one
    queue.fill(store, pipeline.STEPS)
    store.update("work", {"subject": case}, {"waiting_on": "genie_one", "not_before": util.iso(util.now() + timedelta(hours=5))})
    pipeline.run(store, H.BASE, platform)
    assert store.get("cases", case)["state"] != "open"


# ---- steps written down before they are taken -----------------------------------------------------------------------

def test_a_step_cut_short_anywhere_is_finished_once(one):
    store, case, _ = one
    start = store.get("cases", case)
    for k in range(1, 9):
        for mode in ("before", "after"):
            store.update("cases", {"case_id": case}, {"state": "open"})
            logged, done = store.count("activity_log", {"action": "case.state"}), store.count("intents", {"state": "done"})
            store.arm({k}, "outage", mode)
            try:
                cases.set_state(store, case, "review", "tester", was="open", note="n")
            except StoreUnavailable:
                pass
            hit = bool(store.hit)
            store.armed = store.down = False
            store.hit = []
            begun = store.count("intents", {"state": "open"}) + store.count("intents", {"state": "done"}) - done
            assert intents.replay(store, case) in (0, 1) and intents.replay(store, case) == 0
            if begun:
                assert store.get("cases", case)["state"] == "review" and store.count("activity_log", {"action": "case.state"}) == logged + 1
            else:
                assert store.get("cases", case)["state"] == "open" and store.count("activity_log", {"action": "case.state"}) == logged
            if not hit:
                return
    assert start is None, "the step has more writes than this test covers"


@pytest.mark.parametrize("cut", [1, 2, 3])
def test_a_move_asked_for_again_after_an_error_is_logged_once(one, cut):
    """A reviewer's click ends in an error after the move was written down, and is made again."""
    store, case, _ = one
    store.arm({1 + cut}, "burst", "before")         # the case's row, its log entry, the mark that the step is done
    with pytest.raises(StoreUnavailable):
        cases.set_state(store, case, "act", "reviewer@example.invalid")
    store.armed = False
    cases.set_state(store, case, "act", "reviewer@example.invalid")
    assert store.get("cases", case)["state"] == "act"
    assert store.count("activity_log", {"subject": case, "action": "case.state", "actor": "reviewer@example.invalid"}) == 1


def test_a_step_finished_late_does_not_undo_what_happened_since(one):
    store, case, _ = one
    late = intents.begin(store, "case.move", case, "act", [{"do": "update", "table": "cases", "where": {"case_id": case, "state": "open"}, "values": {"state": "act"}}])
    store.update("cases", {"case_id": case}, {"state": "close"})
    intents.apply(store, late)
    assert store.get("cases", case)["state"] == "close"


def test_a_move_that_somebody_was_quicker_than_leaves_no_trace(one):
    """A worker closes a case it found in `close`. An admin's rollback moved the case to review a moment before."""
    store, case, _ = one
    before = [intents.log("rules", "verdict.issued", case)]
    store.update("cases", {"case_id": case}, {"state": "review"})
    entries = store.count("activity_log")
    assert cases.set_state(store, case, "learn", "pipeline", was="close", before=before, after=[intents.log("librarian", "case.learned", case), intents.alert("x", "y", case)]) is False
    assert store.get("cases", case)["state"] == "review" and store.count("clusters", {"case_id": case, "open": True}) == 1
    assert store.count("activity_log") == entries + 1 and store.count("activity_log", {"action": "verdict.issued"}) == 1 and not store.count("alerts")
    assert not store.count("intents", {"state": "open"}), "it is settled: nobody tries again"
    assert cases.set_state(store, case, "act", "reviewer@example.invalid") is True, "without `was` a person moves it from wherever it is"


def test_a_rollback_during_the_last_step_wins(one, monkeypatch):
    """The same race through the pipeline itself: the case stays open for the reviewer, and is not called learned."""
    store, case, platform = one
    H.drive(store, platform)
    fix = store.select("fixes", {"case_id": case, "state": "watching"})[0]
    cases.set_state(store, case, "close", "test")
    learn, raced = pipeline._learn, []

    def slow(*a):
        out = learn(*a)
        if not raced:
            raced.append(approvals.rollback(store, H.BASE, platform, fix["fix_id"], "admin@example.invalid", "It made other answers worse."))
        return out
    monkeypatch.setattr(pipeline, "_learn", slow)
    said = store.count("activity_log", {"action": "case.learned"})
    pipeline.run(store, H.BASE, platform)
    assert raced and store.get("cases", case)["state"] == "review" and store.count("activity_log", {"action": "case.learned"}) == said
    assert store.select("activity_log", {"action": "case.state"}, order="time desc", limit=1)[0]["detail"] == {"state": "review"}


def test_an_open_case_can_be_joined_again(one):
    store, case, platform = one
    can = lambda: store.count("clusters", {"case_id": case, "open": True}) == 1  # noqa: E731
    done = _finished(store, platform, case)
    assert not can()
    cases.reopen(store, done, "why", "tester")
    assert can()
    cases.set_state(store, case, "learn", "tester")
    assert not can()
    cases.set_state(store, case, "review", "tester")
    assert can()


def test_two_who_reopen_a_case_reopen_it_once(one):
    store, case, platform = one
    done = _finished(store, platform, case)
    for who in ("intake", "watch"):
        cases.reopen(store, done, "why", who)
    assert store.get("cases", case)["reopened"] == 1 and [a["actor"] for a in store.select("activity_log", {"action": "case.reopened"})] == ["intake"]
    cases.set_state(store, case, "review", "admin@example.invalid")
    cases.reopen(store, {**done, "reopened": 1}, "why", "watch")        # it had read the case before the admin moved it
    assert store.get("cases", case)["state"] == "review" and store.count("activity_log", {"action": "case.reopened"}) == 1


def test_two_changes_in_one_instant_are_two_versions(one, monkeypatch):
    """A turn joins in the same millisecond in which a worker wrote the case. `seen` must tell the two apart."""
    store, case, _ = one
    at = store.get("cases", case)["updated_at"]
    monkeypatch.setattr(cases.util, "iso", lambda v=None, real=util.iso: at if v is None else real(v))
    cases._join(store, case, "t_new")
    c = store.get("cases", case)
    assert "t_new" in c["turn_ids"] and c["updated_at"] > at


def test_a_verdict_finished_late_leaves_the_one_a_person_gave_since(one):
    store, case, platform = one
    pipeline.run(store, H.BASE, platform)
    c = store.get("cases", case)
    v = {"verdict": "ai_wrong", "sub_cause": "wrong_source", "confidence": 0.5, "rule": "a_rule"}
    _, late = pipeline._issue(store, c, v)
    _, person = pipeline._issue(store, c, {**v, "confidence": 1.0, "rule": "human_review"}, reviewer="reviewer@example.invalid", outcome="overturned", reason="r")
    intents.run(store, "verdict.issue", case, None, person)
    intents.run(store, "verdict.issue", case, None, late)
    assert not store.select("verdicts", {"case_id": case, "rule": "human_review"})[0]["superseded"]


def test_a_late_log_entry_carries_the_time_it_was_written(one):
    """An entry with an old time would look like one slipped into a stretch of the log that is already sealed."""
    store, case, _ = one
    intents.begin(store, "x", case, None, [intents.log("a", "case.noted", case, {"k": 1})])
    planned = util.iso()
    H.later(300)
    assert intents.replay(store, older_than_minutes=5) == 1
    row = store.select("activity_log", {"action": "case.noted"})[0]
    assert row["time"] > util.iso(util.parse_ts(planned) + timedelta(hours=4)) and row["detail"]["planned_at"] <= planned and row["detail"]["k"] == 1


@pytest.mark.parametrize("table", ["settings", "activity_log", "approvals", "benchmark", "turns"])
def test_an_effect_reaches_only_the_tables_of_a_case(store, table):
    it = intents.begin(store, "x", "c", None, [{"do": "insert", "table": table, "row": {}}])
    with pytest.raises(StoreError):
        intents.apply(store, it)


def test_one_step_that_cannot_be_finished_does_not_hold_up_the_others(store):
    intents.begin(store, "x", "c1", None, [{"do": "insert", "table": "settings", "row": {}}])
    intents.begin(store, "x", "c2", None, [intents.log("a", "case.noted", "c2")])
    with pytest.raises(StoreError):
        intents.replay(store)
    assert store.count("activity_log", {"subject": "c2"}) == 1


# ---- reopening ------------------------------------------------------------------------------------------------------

def _finished(store, platform, case):
    H.drive(store, platform, reconciling=False)
    assert store.get("cases", case)["state"] == "learn"
    return store.get("cases", case)


def test_reopening_is_one_write_and_what_was_drafted_before_is_history(one):
    """reliability-4: the reopening was read from the log. With the entry lost, the case closed on the old fixes."""
    store, case, platform = one
    done = _finished(store, platform, case)
    H.later(60)
    cases.reopen(store, done, "the pattern failed again after its fix", "intake", {"turn_id": "t9"}, turn_id="t9")
    store._run("DELETE FROM activity_log WHERE action = 'case.reopened'", [])
    c = store.get("cases", case)
    assert c["state"] == "investigate" and c["reopened"] == 1 and c["reopened_at"] and "t9" in c["turn_ids"]
    assert pipeline.current_fixes(store, case) == []


def test_a_watch_that_was_cut_short_still_reopens_the_case(one):
    """reliability-4: the fix was marked confirmed, the reopening was lost, and nothing looked again."""
    store, case, platform = one
    _finished(store, platform, case)
    fix = store.select("fixes", {"case_id": case, "state": "watching"})[0]
    H.later(15 * 24 * 60)
    store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "confirmed", "watch_result": {"helped": False, "before": 0.4, "after": 0.3}})
    out = reconcile.run(store, H.BASE, platform)
    c = store.get("cases", case)
    assert out["repaired"] == {"a_fix_that_did_not_help_reopens_its_case": 1} and c["state"] == "investigate" and c["reopened_by_fix"] == fix["fix_id"]
    assert pipeline.current_fixes(store, case) == []
    H.drive(store, platform)
    assert store.get("cases", case)["state"] == "learn" and store.get("cases", case)["reopened"] == 1
    assert reconcile.run(store, H.BASE, platform)["repaired"] == {}, "it is not reopened a second time for the same fix"


def test_the_watch_as_it_is_today_leaves_no_old_draft_in_the_way(one):
    """core/fixes.py watch reopens the case without `reopened_at`. The next investigation notices."""
    store, case, platform = one
    _finished(store, platform, case)
    fix = store.select("fixes", {"case_id": case, "state": "watching"})[0]
    H.later(15 * 24 * 60)
    store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "confirmed", "watch_result": {"helped": False}})
    store.update("cases", {"case_id": case}, {"state": "investigate", "reopened": 1, "closed_at": None, "updated_at": util.iso()})
    before = {f["fix_id"] for f in store.select("fixes")}
    pipeline.run(store, H.BASE, platform)
    if store.get("cases", case)["state"] == "review":           # whether a person looks first is the evidence's business, not this test's
        pipeline.review(store, H.BASE, platform, case, "reviewer@example.invalid", "confirmed", "Reviewed and the verdict is right.")
        pipeline.run(store, H.BASE, platform)
    c, new = store.get("cases", case), [f for f in store.select("fixes") if f["fix_id"] not in before]
    assert c["state"] == "prove" and c["reopened_at"] and c["reopened_by_fix"] == fix["fix_id"] and {"ontology_page", "reply"} <= {f["type"] for f in new}


def test_the_same_verdict_on_other_evidence_is_a_new_verdict(one):
    """A repeated step finds its own verdict and leaves it. A second look that ends the same way for other reasons is
    issued, or the case would show reasons that no longer hold."""
    store, case, _ = one
    v = {"verdict": "ai_wrong", "sub_cause": "wrong_source", "confidence": 0.9, "rule": "r1", "support": {"a": 1}, "needs_review": False, "contributing": [], "review_reasons": []}
    first = pipeline._write_verdict(store, store.get("cases", case), v)
    H.later(5)
    store.update("cases", {"case_id": case}, {"updated_at": util.iso()})       # somebody acted on the case in between
    assert pipeline._write_verdict(store, store.get("cases", case), v) == first
    for change in ({"support": {"a": 2}}, {"contributing": [{"cause": "ai_wrong:wrong_time_window"}]}, {"needs_review": True, "review_reasons": ["thin_evidence"]}):
        v = {**v, **change}
        new = pipeline._write_verdict(store, store.get("cases", case), v)
        assert [x["verdict_id"] for x in store.select("verdicts", {"case_id": case, "superseded": False})] == [new] != [first], change
        first = new


# ---- the reconciler -------------------------------------------------------------------------------------------------

def test_the_reconciler_finds_nothing_on_a_healthy_board(board):
    path, _ = board
    with H.clock():
        store = H.copy_of(path)
        platform = H.platform_for(store)
        H.drive(store, platform, reconciling=False)
        H.later(60)
        assert reconcile.run(store, H.BASE, platform) | {"at": 0} == {"at": 0, "repaired": {}, "broken": {}, "unchecked": []}


def _broken_boards():
    """name -> (what is done to a finished case, the rule that must put it right, how to see that it did)"""
    def lose_log(action):
        return lambda s, c: s._run("DELETE FROM activity_log WHERE action = ?", [action])

    def forget_the_nudge(s, c):
        s.update("cases", {"case_id": c}, {"state": "prove"})
        row = s.get("cases", c)
        s.update("work", {"subject": c}, {"state": "done", "seen": f"prove@{row['updated_at']}"})

    def notice_without_a_link(s, c):
        f = s.select("fixes", {"type": "recall_notice"}, limit=1)[0]
        rid = f["undo"]["recall_id"]
        s.update("fixes", {"fix_id": f["fix_id"]}, {"state": "drafted", "undo": {}, "handoff_ref": rid})
        s.update("recalls", {"recall_id": rid}, {"state": "awaiting_signoff"})
        s.insert("fixes", {**f, "fix_id": "fix_twin", "state": "drafted", "undo": {}, "handoff_ref": rid})

    def recall_without_a_notice(s, c):
        f = s.select("fixes", {"type": "recall_notice"}, limit=1)[0]
        s.update("recalls", {"recall_id": f["undo"]["recall_id"]}, {"state": "awaiting_signoff"})
        s.delete("fixes", {"fix_id": f["fix_id"]})

    def two_verdicts(s, c):
        s.update("verdicts", {"case_id": c}, {"superseded": False})
        v = s.select("verdicts", {"case_id": c}, limit=1)[0]
        s.insert("verdicts", {**v, "verdict_id": "vdt_older", "created_at": util.ago(days=1)})

    def desk(s, c):
        return s.count("fixes", {"type": "recall_notice", "state": "awaiting_approval"}) == 1 and s.count("fixes", {"fix_id": "fix_twin"}) in (0, 1)
    return {
        "a send without its entry": (lose_log("fix.handed_off"), "what_was_sent_is_on_record", lambda s, c: s.count("activity_log", {"action": "fix.handed_off"}) == s.count("fixes")),
        "a decision without its entry": (lose_log("fix.approved"), "a_decision_is_in_the_log", lambda s, c: s.count("activity_log", {"action": "fix.approved"}) == s.count("fixes")),
        "a recall that was sent and not marked": (lambda s, c: s.update("recalls", {"state": "notified"}, {"state": "awaiting_signoff"}), "what_was_sent_is_on_record",
                                                  lambda s, c: not s.count("recalls", {"state": "awaiting_signoff"})),
        "a case nobody was told to go on with": (forget_the_nudge, "cases_move_on", lambda s, c: s.count("work", {"subject": c, "state": "queued"}) == 1),
        "a notice that never reached the desk": (notice_without_a_link, "every_recall_reaches_the_desk", desk),
        "a recall without a notice": (recall_without_a_notice, "every_recall_reaches_the_desk", desk),
        "two verdicts in force": (two_verdicts, "a_verdict_replaces_the_one_before", lambda s, c: [v["verdict_id"] != "vdt_older" for v in s.select("verdicts", {"case_id": c, "superseded": False})] == [True]),
        "a closed case that can still be joined": (lambda s, c: s.update("clusters", {"case_id": c}, {"open": True}), "open_cases_can_be_joined", lambda s, c: not s.count("clusters", {"case_id": c, "open": True})),
        "a case waiting for a service that answers": (lambda s, c: s.update("work", {"subject": c}, {"state": "queued", "waiting_on": "genie_one"}), "nothing_waits_for_a_service_that_answers",
                                                      lambda s, c: s.count("work", {"waiting_on": None}) == 1),
    }


@pytest.mark.parametrize("name", list(_broken_boards()))
def test_the_reconciler_puts_right(one, name):
    store, case, platform = one
    _finished(store, platform, case)
    spoil, rule, right = _broken_boards()[name]
    spoil(store, case)
    H.later(60)
    out = reconcile.run(store, H.BASE, platform)
    assert rule in out["repaired"] and not out["broken"] and right(store, case), out
    assert any(a["subject"] == rule for a in store.select("activity_log", {"action": "reconcile.repaired"}))
    H.later(60)
    assert rule not in reconcile.run(store, H.BASE, platform)["repaired"]


def test_every_kind_of_decision_is_known_to_the_reconciler(one):
    """Each decision the schema allows, logged by its own module: nothing is added. Without its entry: one, once.
    A draft sent back twice has two decisions, and both entries count."""
    from board.schema import DECISIONS
    store, case, platform = one
    _finished(store, platform, case)
    store._run("DELETE FROM approvals", [])
    fix = {"case_id": case, "type": "ontology_page", "state": "rejected", "created_at": util.iso()}
    for d in DECISIONS:
        for twice in range(2):
            for logged in (True, False):
                name = f"{d}_{logged}"
                store.insert_absent("fixes", [{**fix, "fix_id": name}])
                store.insert("approvals", {"approval_id": f"{name}_{twice}", "fix_id": name, "decision": d, "mode": "manual", "approver": "approver@example.invalid", "reason": "r", "time": util.iso()})
                if logged:
                    store.insert("activity_log", {"activity_id": f"{name}_{twice}", "time": util.iso(util.now() + timedelta(seconds=1)), "actor": "approver@example.invalid", "action": f"fix.{d}", "subject": name, "detail": {}})
        H.later(1)
    H.later(60)
    assert reconcile.run(store, H.BASE, platform)["repaired"] == {"a_decision_is_in_the_log": len(DECISIONS)}
    for d in DECISIONS:
        assert store.count("activity_log", {"action": f"fix.{d}", "subject": f"{d}_True"}) == 2
        late = store.select("activity_log", {"action": f"fix.{d}", "subject": f"{d}_False"})
        assert [a["actor"] for a in late] == ["approver@example.invalid"] and late[0]["detail"]["recorded_late"]
    for _ in range(3):
        H.later(60)
        assert reconcile.run(store, H.BASE, platform)["repaired"] == {}


def test_a_case_that_is_being_worked_is_left_to_its_worker(one):
    """A recall whose notice the worker is about to draft is no gap in the records."""
    store, case, platform = one
    _finished(store, platform, case)
    _broken_boards()["a recall without a notice"][0](store, case)
    store.update("work", {"subject": case}, {"state": "leased", "lease_owner": "w", "lease_until": util.iso(util.now() + timedelta(hours=3))})
    H.later(60)
    assert "every_recall_reaches_the_desk" not in reconcile.run(store, H.BASE, platform)["repaired"]


@pytest.mark.parametrize("was_broken", [False, True])
@pytest.mark.parametrize("where", ["check", "repair"])
def test_records_that_could_not_be_read_are_not_called_wrong(one, monkeypatch, where, was_broken):
    """The store or a service did not answer. That is no finding about the records, and no all-clear either."""
    store, case, platform = one
    _finished(store, platform, case)
    rule, found = "cases_move_on", {"broken": lambda s: iter([(case, None)]), "check": lambda s: (_ for _ in ()).throw(StoreUnavailable("gone")),
                                    "repair": lambda s: iter([(case, lambda: (_ for _ in ()).throw(Unavailable("gone")))])}
    if was_broken:
        monkeypatch.setattr(reconcile._Run, rule, found["broken"])
        reconcile.run(store, H.BASE, platform)
    monkeypatch.setattr(reconcile._Run, rule, found[where])
    out = reconcile.run(store, H.BASE, platform)
    assert out["unchecked"] == [rule] and out["broken"] == ({rule: [case]} if was_broken else {})
    assert store.count("alerts", {"kind": "invariant_broken"}) == was_broken
    monkeypatch.undo()
    out = reconcile.run(store, H.BASE, platform)
    assert not out["unchecked"] and not out["broken"]


def test_what_cannot_be_repaired_is_said_once_a_day(one):
    store, case, platform = one
    _finished(store, platform, case)
    fix = store.select("fixes", {"case_id": case}, limit=1)[0]
    store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "sending", "undo": {"sending_since": util.ago(hours=3)}})
    for _ in range(3):
        out = reconcile.run(store, H.BASE, platform)
    assert out["broken"] == {"no_send_is_left_undecided": [fix["fix_id"]]} and store.count("alerts", {"kind": "invariant_broken"}) == 1
    assert "Records that do not agree and could not be repaired" in health.check(store, H.BASE)["breached"]
    assert next(i for i in incidents.derive(store, H.BASE) if i["kind"] == "invariant_broken")["status"] == "open"
    store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "handed_off"})
    H.later(5)
    assert not reconcile.run(store, H.BASE, platform)["broken"]
    assert next(i for i in incidents.derive(store, H.BASE) if i["kind"] == "invariant_broken")["status"] == "resolved"


# ---- several causes -------------------------------------------------------------------------------------------------

def test_every_cause_reaches_the_steward_and_none_is_dropped_in_silence(one, monkeypatch):
    store, case, platform = one
    from rules import engine
    real, given = engine.decide, []
    causes = [{"cause": "ai_wrong:wrong_source", "asset": "a.b.c", "basis": "experiment"}, {"cause": "ai_wrong:wrong_time_window", "asset": "x.y.z", "basis": "experiment"}]
    monkeypatch.setattr(engine, "decide", lambda *a, **k: {**real(*a, **k), "contributing": causes})
    draft = pipeline.steward.draft
    # The Steward drafts every cause it is given. One that forgot the second cause must not go unnoticed.
    monkeypatch.setattr(pipeline.steward, "draft", lambda ctx, verdict, **k: given.append(verdict) or [r for r in draft(ctx, verdict, **k) if r["cause"] != "wrong_time_window"])
    pipeline.run(store, H.BASE, platform)
    c = store.get("cases", case)
    assert given[0]["contributing"] == causes and "x.y.z" in c["assets"]
    assert "wrong time window" in c["note"] and store.select("activity_log", {"action": "fix.cause_without_draft"})[0]["detail"] == {"causes": ["wrong_time_window"]}


def test_a_cause_without_a_draft_is_named_even_when_the_first_try_was_cut_short_after_drafting(one, monkeypatch):
    store, case, platform = one
    from rules import engine
    real, move, draft, cut, drafted = engine.decide, pipeline.set_state, pipeline.steward.draft, [], []
    monkeypatch.setattr(engine, "decide", lambda *a, **k: {**real(*a, **k), "contributing": [{"cause": "ai_wrong:wrong_time_window", "asset": None, "basis": "experiment"}]})

    def forgetful(*a, **k):         # a Steward that drafts nothing for the second cause: no row of it either, or the retry would rightly find it
        drafted.append(1)
        rows = draft(*a, **k)
        for r in rows:
            if "wrong_time_window" in str(r["cause"]):
                store.delete("fixes", {"fix_id": r["fix_id"]})
        return [r for r in rows if "wrong_time_window" not in str(r["cause"])]
    monkeypatch.setattr(pipeline.steward, "draft", forgetful)

    def once(st, cid, state, *a, **k):
        if state == "prove" and not cut:
            cut.append(st.count("fixes", {"case_id": cid}))
            raise ConnectionError("the store went away")
        return move(st, cid, state, *a, **k)
    monkeypatch.setattr(pipeline, "set_state", once)
    H.drive(store, platform)
    assert cut[0] and drafted == [1], "the drafts were there already"
    assert "wrong time window" in store.get("cases", case)["note"] and store.count("activity_log", {"action": "fix.cause_without_draft"}) == 1


def test_a_draft_for_each_cause_leaves_no_note_and_is_proved_against_its_own(one, monkeypatch):
    store, case, platform = one
    from rules import engine
    real, proved = engine.decide, []
    monkeypatch.setattr(engine, "decide", lambda *a, **k: {**real(*a, **k), "contributing": [{"cause": "ai_wrong:wrong_time_window", "asset": None, "basis": "experiment"}]})
    prove = pipeline.fixlib.prove
    monkeypatch.setattr(pipeline.fixlib, "prove", lambda ctx, fix, verdict: proved.append((fix["type"], verdict["sub_cause"])) or prove(ctx, fix, verdict))
    pipeline.run(store, H.BASE, platform)
    assert sorted(proved) == [("agent_instruction", "wrong_time_window"), ("ontology_page", "wrong_source")]
    assert not store.get("cases", case)["note"] and not store.count("activity_log", {"action": "fix.cause_without_draft"})


# ---- the log of failures --------------------------------------------------------------------------------------------

def test_a_crash_in_a_step_can_be_followed_from_the_case_to_the_frame(one, monkeypatch, caplog):
    """reliability-5: a worker's error left its kind in a table and nothing anywhere else. Now: one line, no text."""
    store, case, platform = one
    logging.getLogger("arbiter.failure").disabled = False
    monkeypatch.setitem(pipeline.STEPS, "verdict", lambda *a: {}["dana@example.invalid"])
    with caplog.at_level(logging.ERROR, "arbiter.failure"):
        assert pipeline.run(store, H.BASE, platform)["failed_queued"] == 1
    ref = store.get("work", queue.work_id("advance", case))["error_ref"]
    run = store.select("work_runs", {"subject": case})[0]
    span = store.select("spans", {"error_ref": ref})
    lines = [json.loads(r.message) for r in caplog.records if r.name == "arbiter.failure"]
    assert ref and run["error_ref"] == ref and [s["step"] for s in span] == ["verdict"] and span[0]["trace_id"] == run["trace_id"] and [x["error_ref"] for x in lines] == [ref]
    assert "dana" not in caplog.text + str(span) + str(run) and lines[0]["error"] == "KeyError" and lines[0]["case_id"] == case
    assert any(f.startswith("tests/reliability/test_flow.py:") for f in lines[0]["frames"]) and any(f.startswith("core/pipeline.py:") for f in lines[0]["frames"])
    assert {s["step"] for s in store.select("spans", {"trace_id": run["trace_id"]})} == {"open", "enrich", "investigate", "verdict"}


def test_a_job_that_fails_exits_red_with_a_reference_and_no_text(monkeypatch, capsys, caplog):
    def boom(*a, **k):
        raise RuntimeError("question of dana@example.invalid")
    monkeypatch.setattr(jobs, "job", boom)
    monkeypatch.setattr(sys, "argv", ["run", "health"])
    with pytest.raises(SystemExit) as exc:
        jobs.main()
    said = capsys.readouterr()
    assert exc.value.code == 1 and "dana" not in said.out + said.err + caplog.text and "job health failed: err_" in caplog.text


def test_the_spans_never_undo_the_work(one, monkeypatch):
    store, case, platform = one
    real = store.insert
    monkeypatch.setattr(store, "insert", lambda table, rows: (_ for _ in ()).throw(StoreUnavailable("x")) if table == "spans" else real(table, rows))
    assert pipeline.run(store, H.BASE, platform) == {"prove": 1} and store.get("cases", case)["state"] == "prove"


# ---- the platform behind the breakers -------------------------------------------------------------------------------

def test_a_call_is_counted_once_even_when_the_adapter_reports_it_too(one):
    store, _, platform = one
    breaker.use(store, H.BASE)

    def ask(*a, **k):
        breaker.record("genie_one", False)
        raise Unavailable("HTTP 503")
    platform._platform.ask = ask
    held = pipeline.Held(platform, lambda: None)
    for n in range(4):
        with pytest.raises(Unavailable) as exc:
            held.ask("q")
        assert exc.value.dependency == "genie_one" and breaker.status(store) == {}, n
    with pytest.raises(Unavailable):
        held.ask("q")
    assert list(breaker.status(store)) == ["genie_one"]
    with pytest.raises(breaker.Open):
        held.ask("q")
    assert platform.calls["ask"] == 5


def test_an_error_that_is_an_answer_does_not_open_a_breaker(one):
    store, _, platform = one
    breaker.use(store, H.BASE)
    platform._platform.verify = lambda *a, **k: 1 / 0
    for _ in range(20):
        with pytest.raises(ZeroDivisionError):
            pipeline.Held(platform, lambda: None).verify("q")
    assert breaker.status(store) == {}


# ---- intake ---------------------------------------------------------------------------------------------------------

def test_intake_that_dies_anywhere_is_completed_by_the_next(make_world):
    """Every 40th write of an intake run (every one with ARBITER_DEEP=1): the board ends as after a clean run."""
    from fixtures.generate import seed

    def fresh():
        s = H.Faulty()
        s.ensure_schema()
        seed(s, H.BASE)
        return s

    def end(s):
        cs = s.select("cases")
        return (sorted((c["turn_id"], c["state"], len(c["turn_ids"])) for c in cs), s.count("turns"), s.count("turns_redacted"), s.count("signals"), s.count("scores"),
                s.count("intake_shares"), s.count("activity_log", {"action": "case.opened"}), s.count("activity_log", {"action": "case.joined"}), s.count("intents", {"state": "open"}))
    with H.clock():
        clean = fresh()
        clean.arm((), "outage", "before")
        intake.run(clean, H.BASE)
        writes, want = clean.writes, end(clean)
        for k in range(1, writes + 1, 1 if H.DEEP else 40):
            for mode in ("before", "after"):
                s = fresh()
                s.arm({k}, "outage", mode)
                with pytest.raises(StoreUnavailable):
                    intake.run(s, H.BASE)
                s.armed = s.down = False
                intake.run(s, H.BASE)
                H.later(45)
                reconcile.run(s, H.BASE, H.platform_for(s))
                assert end(s) == want, f"write {k} {mode} ({s.hit})"


# ---- jobs and the bundle --------------------------------------------------------------------------------------------

def _bundle():
    return yaml.safe_load((ROOT / "databricks.yml").read_text())["resources"]["jobs"]


def test_a_long_queue_cannot_hold_up_intake():
    """reliability-9: the workers were tasks of the intake job, which runs one at a time: 52 minutes without intake."""
    tasks = {name: [t["spark_python_task"]["parameters"][0] for t in j["tasks"]] for name, j in _bundle().items()}
    assert tasks["arbiter_intake"] == ["intake"] and tasks["arbiter_workers"] == ["worker"] * 3
    worker = _bundle()["arbiter_workers"]["tasks"][0]["spark_python_task"]["parameters"]
    seconds = int(next(p for p in worker if p.startswith("ARBITER_RUN_SECONDS=")).split("=")[1])
    assert _bundle()["arbiter_workers"]["schedule"]["quartz_cron_expression"] == "0 4/10 * * * ?" and seconds <= 500, "a run ends before the next is due"


def test_every_job_in_the_bundle_exists_ships_paused_and_the_restore_is_never_scheduled():
    source = (ROOT / "jobs" / "run.py").read_text()
    for name, j in _bundle().items():
        for t in j["tasks"]:
            assert f'"{t["spark_python_task"]["parameters"][0]}"' in source, t
        if name in ("arbiter_setup", "arbiter_restore", "arbiter_accept_evidence"):       # started by a person only
            assert "schedule" not in j
        else:
            assert j["schedule"]["pause_status"] == "PAUSED"
    assert _bundle()["arbiter_seal"]["run_as"]["service_principal_name"] == "${var.seal_sp}"


def test_the_seal_jobs_call_the_functions_of_their_module_and_read_no_settings(monkeypatch):
    asked = []
    fake = types.SimpleNamespace(seal=lambda store, cfg: asked.append("seal") or {"sealed": 1}, verify_audit=lambda store, cfg: asked.append("verify") or {"ok": False, "problem_count": 2})
    monkeypatch.setitem(sys.modules, "core.seal", fake)
    import core
    monkeypatch.setattr(core, "seal", fake, raising=False)
    assert jobs.job("seal", None, H.BASE) == {"sealed": 1}
    assert "2 problems" in jobs.failed("verify_audit", jobs.job("verify_audit", None, H.BASE)) and asked == ["seal", "verify"]


def test_jobs_are_red_when_somebody_has_to_know():
    assert jobs.failed("worker", {"prove": 3, "postponed": 9}) is None, "an outage elsewhere is not a failed worker"
    for bad in ({"failed_dead": 1}, {"store_away": 1}, {"set_aside_by_reaper": 1}, {"trouble": 1}):
        assert jobs.failed("worker", bad)
    assert jobs.failed("reconcile", {"broken": {}}) is None and jobs.failed("reconcile", {"broken": {"cases_move_on": ["c1"]}})


def test_retention_takes_what_only_grows(world):
    old, new = util.ago(days=200), util.iso()
    s = world.store
    s.delete("intents", {"state": "done"})
    for n, at in enumerate((old, new)):
        s.insert("intents", [{"intent_id": f"d{n}", "state": "done", "updated_at": at}, {"intent_id": f"o{n}", "state": "open", "updated_at": at}])
        s.insert("metrics", {"metric_id": f"m{n}", "name": "x", "value": 1.0, "at": at})
        s.insert("intake_shares", {"share_id": f"s{n}", "turn_id": "c", "kind": "share", "at": at})
    intake.retention(s, world.cfg)
    assert {r["intent_id"] for r in s.select("intents")} == {"o0", "o1", "d1"}, "a step that is still open is never dropped"
    assert [r["metric_id"] for r in s.select("metrics")] == ["m1"] and s.count("intake_shares", {"share_id": "s0"}) == 0 and s.count("intake_shares", {"share_id": "s1"}) == 1


def test_health_keeps_its_readings(one):
    store, _, platform = one
    pipeline.run(store, H.BASE, platform)
    health.check(store, H.BASE)
    H.later(60)
    health.check(store, H.BASE)
    assert store.count("metrics", {"name": "queue.oldest_queued_minutes"}) == 2 and store.count("metrics", {"name": "cost.statements_p95"}) == 2


def test_the_statements_of_a_case_stay_within_the_budget(board):
    """Bar criterion 20: at most 260 statements for a case, from its opening until it waits for a person, for each of
    the 46 cases and with reruns off and on."""
    path, _ = board
    for reruns in (False, True):
        with H.clock():
            store = H.copy_of(path)
            store.update_setting("features", lambda f: {**f, "reruns": reruns}, "test")
            before = store.statements
            pipeline.run(store, H.BASE, H.platform_for(store))
            each = [w["statements"] for w in store.select("work_runs")]
            assert (store.statements - before) / 46 <= 260 and max(each) <= 260, (reruns, (store.statements - before) / 46, max(each))
