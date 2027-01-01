"""The benchmark, the recalls and the reading of source rows, where a checker, a table or a row is not what was expected."""
from datetime import timedelta

import pytest

from core import benchmark, recalls, util
from core.platform import Asked, HistoryEvent, Platform, Unavailable, Verified
from intake.extract import as_list, as_text, pick
from tests.adapter.fake_workspace import commit

TABLE = "main.finance.orders"


class Checker(Platform):
    name = "sim"

    def __init__(self, cfg, store, reply, history=None):
        super().__init__(cfg, store)
        self.reply, self.past, self.calls = reply, history, 0

    def verify(self, question, at=None, asked=None):
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def resolve(self, turns):
        return Asked(turns[-1]["question"], window_start="2026-11-01", window_end="2026-12-01", segment="North")

    def history(self, asset, until=None):
        return self.past


def test_a_figure_for_another_period_or_segment_is_not_this_figure():
    want = Asked("q", window_start="2026-11-01", window_end="2026-12-01", segment="North")
    for got, same in ((Verified(1.0), True), (Verified(1.0, period_start="2026-11-01", period_end="2026-12-01", segment="north"), True), (Verified(1.0, period_start="2026-10-01", period_end="2026-11-01"), False),
                      (Verified(1.0, period_end="2026-12-31"), False), (Verified(1.0, segment="south"), False), (Verified(1.0, unit="usd"), True)):
        assert benchmark.same_request(want, got) is same
        assert benchmark.same_request(Asked("q"), got) is True, "nothing is known of what was asked, so nothing contradicts it"


def test_what_a_check_does_to_a_benchmark_item(store, cfg):
    """An item is retired only when the checker cannot say, never because the checker broke, was held back or measured something else."""
    for reply, what, state, value in ((Verified(100.4), "same", "active", 100.4), (Verified(140.0), "moved", "active", 140.0), (Verified(None, reason="no_number"), "retired", "retired", 100.0),
                                      (Verified(None, reason="no_route"), "retired", "retired", 100.0), (Verified(None, reason="route_failed"), "unsettled", "active", 100.0),
                                      (Verified(None, reason="not_cleared"), "unsettled", "active", 100.0), (Verified(140.0, segment="south"), "unsettled", "active", 100.0)):
        store._run("DELETE FROM benchmark", [])
        item = store.get("benchmark", benchmark.add(store, "What was churn?", 100.0, "correction"))
        assert benchmark.refresh(store, cfg, Checker(cfg, store, reply), item)[0] == what
        now = store.get("benchmark", item["benchmark_id"])
        assert (now["state"], now["verified_value"]) == (state, value)
    with pytest.raises(Unavailable):
        benchmark.refresh(store, cfg, Checker(cfg, store, Unavailable("down")), item)
    assert store.get("benchmark", item["benchmark_id"])["verified_value"] == 100.0


def test_a_checker_that_can_compute_nothing_retires_nothing(store, cfg):
    """Switched to another route, or moved: it says "no route" to every question. That is about the checker."""
    for i in range(5):
        benchmark.add(store, f"What was churn in segment {i}?", 100.0, "correction")
    p = Checker(cfg, store, Verified(None, reason="no_route"))
    assert (benchmark.reverify(store, cfg, p, max_age_days=0) | {"cost": 0})["kept"] == 5 and store.count("benchmark", {"state": "active"}) == 5
    p.verify = lambda q, at=None, asked=None: Verified(100.0) if "0" in q else Verified(None, reason="no_number") if "1" in q else Verified(None, reason="route_failed")
    out = benchmark.reverify(store, cfg, p, max_age_days=0)
    assert (out["checked"], out["retired"], out["unsettled"]) == (5, 1, 3) and store.count("benchmark", {"state": "active"}) == 4


def test_a_liked_answer_is_not_kept_on_a_figure_for_another_period(store, cfg):
    turn = {"turn_id": "t1", "time": util.iso(), "question": "What was churn last month?", "answer": "It was 100.", "cited_assets": [TABLE], "person_hash": "p", "team": "finance", "status": "ok", "pattern_key": "k"}
    store.insert("turns", turn)
    store.insert("signals", {"turn_id": "t1", "thumb": "up", "impact_tier": 0, "follow_ups": 0})
    for period, added in (("2026-10-01", 0), ("2026-11-01", 1)):
        out = benchmark.harvest(store, cfg, Checker(cfg, store, Verified(100.0, period_start=period)))
        assert (out["added"], out.get("not_compared", 0)) == (added, 1 - added)


TWO_FIGURES = "Order count was 310. Net revenue was $1,250."


def test_an_answer_is_read_with_what_was_asked(adapter, lake, workspace):
    """Two figures in one answer: which one counts depends on the question. Read without it there is no figure, and the rerun, the
    liked answer and the answer to take back were all passed over."""
    p = adapter()
    workspace.genie = lambda question, who: {"content": [{"type": "text", "text": TWO_FIGURES}], "structuredContent": {}}
    questions = {"What was net revenue last month?": (1250.0, "USD"), "What was order count last month?": (310.0, None)}
    for i, (q, (figure, unit)) in enumerate(questions.items()):
        assert p.ask(q).value == figure
        lake.insert("turns", {"turn_id": f"t{i}", "time": util.iso(), "question": q, "answer": TWO_FIGURES, "cited_assets": [TABLE], "person_hash": f"p{i}", "team": "finance", "status": "ok", "pattern_key": f"k{i}"})
        lake.insert("signals", {"turn_id": f"t{i}", "thumb": "up", "impact_tier": 0, "follow_ups": 0})
    p.verify = lambda q, at=None, asked=None: Verified(questions[q][0], unit=questions[q][1])
    assert benchmark.harvest(lake, p.cfg, p)["added"] == 2
    lake.insert("cases", {"case_id": "c0", "trigger": "thumbs_down", "state": "close", "turn_id": "x", "turn_ids": ["x"], "pattern_key": "k0", "cause": "ai_wrong", "opened_at": util.iso(), "updated_at": util.iso()})
    p.verify = lambda q, at=None, asked=None: Verified(900.0, unit="USD")
    lake.update("signals", {"turn_id": "t0"}, {"thumb": None})
    recalls.sweep(lake, p.cfg, p, lake.get("cases", "c0"))
    assert [(r["turn_id"], r["wrong_value"], r["corrected_value"]) for r in lake.select("recalls")] == [("t0", 1250.0, 900.0)]


@pytest.mark.parametrize("said,found,liked,taken", [
    ("The denial rate last month was 12.5%.", Verified(0.125, unit="fraction"), "added", None),                     # one figure, held as a share of one
    ("The denial rate last month was 12.5%.", Verified(0.125), "added", None),                                      # the same, and the checker names no unit
    ("The denial rate last month was 12.5%.", Verified(12.5, unit="percent"), "added", None),
    ("The denial rate last month was 12.5%.", Verified(0.4, unit="fraction"), "disagreed", (12.5, 40.0)),           # wrong, and both figures as the answer wrote its own
    ("The denial rate last month was 12.5%.", Verified(40.0, unit="percent"), "disagreed", (12.5, 40.0)),
    ("The denial rate last month was 250 bps.", Verified(2.5, unit="percent"), "added", None),
    ("The denial rate last month was 0.5%.", Verified(0.5), "not_compared", None),                                  # half a percent, or a half? Nobody can tell
    ("The denial rate last month was 12.5.", Verified(12500.0), "not_compared", None),                              # a scale apart: in thousands, or a thousand times wrong?
])
def test_an_answer_and_a_check_in_other_terms_are_compared_as_the_verifier_compares_them(store, cfg, said, found, liked, taken):
    turn = {"turn_id": "t1", "time": util.iso(), "question": "What was the denial rate last month?", "answer": said, "cited_assets": [TABLE], "person_hash": "p", "team": "finance", "status": "ok", "pattern_key": "k"}
    store.insert("turns", turn)
    store.insert("signals", {"turn_id": "t1", "thumb": "up", "impact_tier": 0, "follow_ups": 0})
    assert benchmark.harvest(store, cfg, Checker(cfg, store, found)).get(liked) == 1
    store.insert("cases", {"case_id": "c0", "trigger": "thumbs_down", "state": "close", "turn_id": "x", "turn_ids": ["x"], "pattern_key": "k", "cause": "ai_wrong", "opened_at": util.iso(), "updated_at": util.iso()})
    recalls.sweep(store, cfg, Checker(cfg, store, found), store.get("cases", "c0"))
    assert [(r["wrong_value"], pytest.approx(r["corrected_value"])) for r in store.select("recalls")] == ([taken] if taken else [])


@pytest.mark.parametrize("said,found,taken", [("It was 7.02.", 7020.0, [(7.02, 7020.0)]), ("It was 7.020 million.", 7.02e9, [])])        # the second may be 7,020 million, grouped another way
def test_an_answer_a_thousand_times_too_small_is_taken_back_once_that_is_what_the_case_is_about(store, cfg, said, found, taken):
    store.insert("turns", {"turn_id": "t1", "time": util.iso(), "question": "What was churn last month?", "answer": said, "cited_assets": [TABLE], "person_hash": "p", "team": "finance", "status": "ok", "pattern_key": "k"})
    store.insert("cases", {"case_id": "c0", "trigger": "thumbs_down", "state": "close", "turn_id": "x", "turn_ids": ["x"], "pattern_key": "k", "cause": "ai_wrong", "opened_at": util.iso(), "updated_at": util.iso()})
    store.insert("findings", {"finding_id": "f0", "case_id": "c0", "agent": "verifier", "claim": "unit_or_scale_mismatch", "value": {"factor": 1000.0, "stated": "missing"}, "confidence": 0.9, "created_at": util.iso()})
    recalls.sweep(store, cfg, Checker(cfg, store, Verified(found)), store.get("cases", "c0"))
    assert [(r["wrong_value"], r["corrected_value"]) for r in store.select("recalls")] == taken


def test_with_no_checker_switched_on_nothing_is_retired(store, cfg):
    off = cfg.with_overrides({"deployment": {"mode": "databricks"}})
    benchmark.add(store, "What was net revenue last month?", 100.0, "correction")
    p = Checker(off, store, Verified(None, reason="no_route"))
    assert "skipped" in benchmark.reverify(store, off, p, max_age_days=0) and p.calls == 0
    assert store.count("benchmark", {"state": "active"}) == 1


def stale_case(store, answered, sick, others):
    """A case about one answer built on a table, and other answers built on it at other times (hours before the answer; below 0 is after)."""
    base = {"question": "What was net revenue?", "answer": "It was 100.", "cited_assets": [TABLE], "person_hash": "p1", "team": "finance", "status": "ok"}
    store.insert("turns", {**base, "turn_id": "t0", "time": util.iso(answered), "pattern_key": "k0"})
    for name, hours, asset in others:
        store.insert("turns", {**base, "turn_id": name, "time": util.iso(answered - timedelta(hours=hours)), "pattern_key": name, "cited_assets": [asset]})
        store.insert("signals", {"turn_id": name, "impact_tier": 0, "follow_ups": 0})
    store.insert("cases", {"case_id": "c0", "trigger": "thumbs_down", "state": "close", "turn_id": "t0", "turn_ids": ["t0"], "pattern_key": "k0", "cause": "data_wrong", "opened_at": util.iso(), "updated_at": util.iso()})
    for i, v in enumerate(sick):
        store.insert("findings", {"finding_id": f"f{i}", "case_id": "c0", "agent": "lineage", "claim": "source_unhealthy", "value": v, "confidence": 0.9, "created_at": util.iso()})
    return store.get("cases", "c0")


def test_only_answers_given_while_the_table_was_late_are_taken_back(store, cfg):
    """Loaded 100 hours before the answer, due within 36, and loaded again 10 hours after it. The case is closed five days later."""
    answered = util.now() - timedelta(days=5)
    case = stale_case(store, answered, [{"asset": TABLE, "check": "freshness", "age_hours": 100.0}],
                      [("before_the_load", 120, TABLE), ("still_in_time", 80, TABLE), ("late_1", 60, TABLE), ("late_2", -5, TABLE), ("after_the_next_load", -20, TABLE), ("other_table", 30, "main.finance.other"),
                       ("sentinel_x", 20, TABLE)])
    loads = [HistoryEvent(util.iso(answered - timedelta(hours=h)), op, 10, i) for i, (h, op) in enumerate(((100, "data_load"), (-2, "metadata"), (-10, "data_load"), (-34, "data_load")))]
    recalls.sweep(store, cfg, Checker(cfg, store, Verified(None, reason="no_route"), loads), case)
    assert {(r["turn_id"], r["reason"]) for r in store.select("recalls")} == {("late_1", "source_was_stale"), ("late_2", "source_was_stale")}


def test_only_new_rows_end_the_time_a_table_was_late(adapter, lake, workspace):
    """Late when asked, loaded at last 23 hours after. Between the two: nothing, an empty load, a small delete, both, a commit nobody can name."""
    at = "2026-11-10T10:00:00Z"
    empty, delete, odd = commit(2, "2026-11-10 11:00:00", "MERGE", 0), commit(3, "2026-11-10 11:30:00", "DELETE", 3), commit(3, "2026-11-10 16:00:00", "SOMETHING NEW", 9)
    for between, taken, last in (([], "abc", "WRITE"), ([empty], "abc", "WRITE"), ([delete], "abc", "WRITE"), ([empty, delete], "abc", "WRITE"), ([odd], "a", "WRITE"), ([empty], "abc", "TRUNCATE")):      # last: emptied, and not filled until the 11th
        lake.commits[TABLE] = [commit(0, "2026-11-01 00:00:00", "WRITE"), commit(1, "2026-11-08 00:00:00", last), *between, commit(4, "2026-11-11 09:00:00", "WRITE", 1000)]
        util.set_now(util.parse_ts("2026-11-12T00:00:00Z"))
        for t in ("turns", "recalls", "findings", "cases", "signals"):
            lake._run(f"DELETE FROM {lake._table(t)}", [])
        hours = lambda t: (util.parse_ts(at) - util.parse_ts(t)).total_seconds() / 3600  # noqa: E731
        case = stale_case(lake, util.parse_ts(at), [{"asset": TABLE, "check": "freshness", "age_hours": 58.0}],
                          [(n, hours(t), TABLE) for n, t in (("a", "2026-11-10T15:00:00Z"), ("b", "2026-11-10T20:00:00Z"), ("c", "2026-11-11T08:00:00Z"), ("d", "2026-11-11T10:00:00Z"))])
        p = adapter()
        recalls.sweep(lake, p.cfg, p, case)
        assert "".join(sorted(r["turn_id"] for r in lake.select("recalls"))) == taken, between


def test_a_history_that_starts_after_the_case_takes_no_sound_answer_back(adapter, lake, workspace):
    """The case is 40 days old and the table has loaded twice a day since. A first look at its history reaches back 25 days."""
    at = util.parse_ts("2026-11-10T10:00:00Z")
    lake.commits[TABLE] = [commit(0, "2026-11-01 00:00:00", "WRITE")] + [commit(i, util.iso(at + timedelta(hours=12 * i))[:19].replace("T", " "), "WRITE") for i in range(1, 80)]
    util.set_now(at + timedelta(days=40))
    case = stale_case(lake, at, [{"asset": TABLE, "check": "freshness", "age_hours": 226.0}], [("late", -2, TABLE), ("sound_1", -30, TABLE), ("sound_2", -24 * 10, TABLE)])
    p = adapter()
    recalls.sweep(lake, p.cfg, p, case)
    assert [r["turn_id"] for r in lake.select("recalls")] == ["late"]


def test_every_unhealthy_table_is_swept_and_one_that_did_not_matter_is_not(store, cfg):
    answered = util.now() - timedelta(days=1)
    case = stale_case(store, answered, [{"asset": TABLE, "check": "freshness", "age_hours": 100.0}, {"asset": "main.finance.fx", "check": "changed_just_before", "age_hours": 3.0},
                                        {"asset": "main.finance.fine", "check": "freshness", "age_hours": 100.0, "material": "no"}],
                      [("a", 1, TABLE), ("b", 2, "main.finance.fx"), ("b_before", 4, "main.finance.fx"), ("c", 1, "main.finance.fine")])
    recalls.sweep(store, cfg, Checker(cfg, store, Verified()), case)
    assert {(r["turn_id"], r["reason"]) for r in store.select("recalls")} == {("a", "source_was_stale"), ("b", "unknown")}


def test_the_checkers_other_period_takes_no_answer_back(store, cfg):
    """A checker that measured October says nothing about answers for November. Before, each such answer was recalled as wrong."""
    now = util.now()
    for i in range(3):
        store.insert("turns", {"turn_id": f"t{i}", "time": util.iso(now - timedelta(minutes=i)), "question": "What was net revenue?", "answer": "It was 100.", "cited_assets": [TABLE], "person_hash": "p", "team": "finance",
                               "status": "ok", "pattern_key": "k"})
        store.insert("signals", {"turn_id": f"t{i}", "impact_tier": 1, "follow_ups": 0})
    store.insert("cases", {"case_id": "c0", "trigger": "thumbs_down", "state": "close", "turn_id": "t0", "turn_ids": ["t0"], "pattern_key": "k", "cause": "ai_wrong", "opened_at": util.iso(), "updated_at": util.iso()})
    for reply, taken in ((Verified(60.0, period_start="2026-10-01", period_end="2026-11-01"), 0), (Verified(60.0, period_start="2026-11-01", period_end="2026-12-01"), 2)):
        store._run("DELETE FROM activity_log", [])
        p = Checker(cfg, store, reply)
        recalls.sweep(store, cfg, p, store.get("cases", "c0"))
        assert store.count("recalls") == taken and p.calls <= 2


def test_a_path_may_pick_from_a_list():
    row = {"request": '{"messages": [{"role": "user", "content": "first"}, {"role": "user", "content": "last"}]}', "n": {"a": [1, None]}}
    for path, want in (("request.messages.-1.content", "last"), ("request.messages.0.content", "first"), ("request.messages.5.content", None), ("request.messages.-9.content", None), ("request.messages.x", None),
                       ("request.messages.--1", None), ("request.messages.\u0661", None), ("n.a.1", None), ("n.a.0", 1), ("request.messages.99999999999999999999", None), ("", None), (None, None)):
        assert pick(row, path) == want, path


def test_a_strange_cell_does_not_stop_intake():
    deep = "[" * 200_000
    assert pick({"a": deep}, "a.b") is None and as_list(deep) == [deep] and as_text(deep) == deep
    for cell, want in ((None, []), ("", []), ("null", []), ("a.b.c", ["a.b.c"]), ('["a", null]', ["a"]), ({"name": "x"}, [{"name": "x"}]), ('{"name": "x"}', [{"name": "x"}]), ("7", ["7"]), (("a",), ["a"])):
        assert as_list(cell) == want, cell
    assert as_text({"when": util.now()}) and as_text({"text": "hi"}) == "hi"
