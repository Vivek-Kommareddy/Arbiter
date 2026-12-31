"""The benchmark, the recalls and the reading of source rows, where a checker, a table or a row is not what was expected."""
from datetime import timedelta

import pytest

from core import benchmark, recalls, util
from core.platform import Asked, HistoryEvent, Platform, Unavailable, Verified
from intake.extract import as_list, as_text, pick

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
