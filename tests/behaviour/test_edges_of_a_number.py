"""What happens at the exact figure a rule names: a limit, a cap, a pause, a unit of time. Invented data."""
import itertools
import logging
import json
from datetime import datetime, timedelta, timezone

import pytest

from app.backend import exchange
from core import breaker, controls, effect, gate, health, living, log, obs, privacy, queue, stats, util
from core.config import SHIPPED, Config
from core.log import set_setting
from core.platform import Unavailable, get_platform
from intake import cluster
from tests.behaviour.desk import BASE, START, Board


# ---- settings ---------------------------------------------------------------------------------------------------------------------
def test_a_setting_left_out_is_what_the_shipped_file_says():
    bare = Config({"queue": {"workers": 3, "run_seconds": None}, "privacy": {"retention_days": 0, "min_group_size": 0}, "thresholds": {"trust_drop": 0.5}})
    assert bare.setting("queue.run_seconds") is None and (bare.setting("queue.workers"), bare.setting("queue.max_attempts"), bare.setting("slo.decide_hours")) == (3, SHIPPED.get("queue.max_attempts"), SHIPPED.get("slo.decide_hours"))
    assert bare.setting("privacy.min_group_size") == 0 and bare.nonzero("privacy.min_group_size") == SHIPPED.get("privacy.min_group_size") > 0 and bare.nonzero("queue.workers") == 3
    assert (bare.threshold("trust_drop"), bare.threshold("judge_tolerance"), bare.threshold("no such thing", 0.4), bare.threshold("no such thing")) == (0.5, SHIPPED.get("thresholds.judge_tolerance"), 0.4, None)


# ---- time and figures --------------------------------------------------------------------------------------------------------------
def test_times_are_kept_in_one_zone():
    at = datetime(2026, 11, 2, 9, 0, 0, 123456)
    assert util.iso(at) == "2026-11-02T09:00:00.123Z" == util.iso(at.replace(tzinfo=timezone(timedelta(0)))) and util.iso(at.replace(tzinfo=timezone(timedelta(hours=2)))) == "2026-11-02T07:00:00.123Z"


@pytest.mark.parametrize("a,b,same", [(0.0, 0.001, False), (0.0, 1e-12, True), (0.0, 1e-9, False), (100, 102, True), (100, 102.1, False), (-100, -98, True), (-5, 5, False), (0, 0, True), (None, 1, None), (1, None, None)])
def test_two_figures_within_the_tolerance_are_one(a, b, same):
    assert util.same_number(a, b, 0.02) is same and util.same_number(b, a, 0.02) is same


def test_a_share_has_three_places_and_none_of_nothing():
    assert (util.share(2, 3), util.share(0, 7), util.share(5, 0), util.share(0.5, 8)) == (0.667, 0.0, None, 0.062)


# ---- money of the day --------------------------------------------------------------------------------------------------------------
def test_reruns_stop_when_the_days_money_is_spent():
    b = Board(reruns=True)
    b.cfg = Config({**b.cfg.data, "budget": {**b.cfg.data["budget"], "rerun_spend_cap_per_day": 1.0, "enforce_quiet_hours": False}})
    controls.spend(b.store, 0.99)
    assert controls.reruns_allowed(b.store, b.cfg) is None
    controls.spend(b.store, 0.01)
    assert controls.reruns_allowed(b.store, b.cfg) == "budget" and controls.spent_today(b.store) == 1.0
    b.later(hours=14, minutes=59)
    assert controls.reruns_allowed(b.store, b.cfg) == "budget"
    b.later(minutes=1)
    assert controls.reruns_allowed(b.store, b.cfg) is None and controls.spent_today(b.store) == 0.0, "a new day starts at midnight"


@pytest.mark.parametrize("window,open_at", [([1, 5], {1, 2, 3, 4}), ([22, 2], {22, 23, 0, 1}), ([0, 24], set(range(24))), ([], set(range(24))), ([7], set(range(24)))])
def test_reruns_keep_to_the_quiet_hours(window, open_at):
    b = Board(reruns=True)
    b.cfg = Config({**b.cfg.data, "budget": {**b.cfg.data["budget"], "quiet_hours_utc": window, "enforce_quiet_hours": True}})
    got = {(START + timedelta(hours=k)).hour for k in range(24) if util.set_now(START + timedelta(hours=k)) is None and controls.reruns_allowed(b.store, b.cfg) is None}
    assert got == open_at


# ---- a service that is away ----------------------------------------------------------------------------------------------------------
def test_the_pause_doubles_with_every_failure_up_to_its_limit():
    b = Board()
    util.set_now(START)
    book = breaker.use(b.store, b.cfg) or breaker
    book = type("Book", (), {"failures": 5, "open_seconds": 60.0, "max_open_seconds": 900.0})
    wait = lambda n: (util.parse_ts(breaker._until(book, n)) - START).total_seconds()  # noqa: E731
    assert [wait(n) for n in (1, 5, 6, 7, 8, 9, 400)] == [60, 60, 120, 240, 480, 900, 900]
    book.max_open_seconds = 10 ** 9
    assert wait(25) == 60 * 2 ** 20 == wait(26), "it never grows past a fortnight's worth, whatever the setting says"


def test_a_case_that_waits_for_a_service_waits_longer_each_time():
    b = Board()
    set_ = lambda: b.store.get("work", "w")  # noqa: E731
    b.add("work", work_id="w", kind="advance", subject="c", state="leased", lease_owner="me", attempts=1, result=None)
    pause = []
    for _ in range(8):
        b.store.update("work", {"work_id": "w"}, {"state": "leased", "lease_owner": "me", "attempts": 1})
        assert queue.postpone(b.store, b.cfg, set_(), Unavailable("genie", "down"), 0.0) == "postponed"
        pause.append(round((util.parse_ts(set_()["not_before"]) - util.now()).total_seconds()))
        assert set_()["attempts"] == 0
    assert all(y >= x for x, y in zip(pause, pause[1:])) and pause[-1] <= queue.LONGEST_PAUSE * 1.5 and set_()["result"] == "postponed 8"


# ---- what a failure leaves behind ----------------------------------------------------------------------------------------------------
def test_a_failure_is_logged_once_with_what_caused_it(caplog):
    def chain(n):
        try:
            if n:
                chain(n - 1)
            else:
                raise KeyError("the words stay out of the log")
        except Exception as e:
            raise ValueError(n) from e
    with pytest.raises(ValueError) as got:
        chain(6)
    with caplog.at_level(logging.ERROR):
        ref = obs.failure(got.value)
        assert obs.failure(got.value) == ref
    (line,) = [json.loads(r.message) for r in caplog.records if "error_ref" in r.message]
    assert line["error_ref"] == ref and line["error"] == "ValueError" and line["caused_by"] == ["ValueError"] * 4 and "words" not in json.dumps(line)


def test_a_step_is_timed_in_milliseconds(monkeypatch):
    b, clock = Board(), itertools.chain([100.0, 102.5], itertools.repeat(102.5))
    monkeypatch.setattr(obs.time, "time", lambda: next(clock))
    with obs.span(b.store, "one step"):
        pass
    assert [(r["step"], r["duration_ms"], r["outcome"]) for r in b.store.select("spans")] == [("one step", 2500, "ok")]


@pytest.mark.parametrize("error,outcome", [(obs.LostLease("x"), "stopped"), (Unavailable("genie", "down"), "failed"), (ValueError("x"), "failed"), (KeyboardInterrupt(), "failed")])
def test_how_a_step_ended(error, outcome):
    b = Board()
    with pytest.raises(type(error)), obs.span(b.store, "s", agent="reader"):
        raise error
    (row,) = b.store.select("spans")
    assert (row["outcome"], row["agent"]) == (outcome, "reader") and bool(row["error_ref"]) is (outcome == "failed") and bool(row["error_type"]) is (outcome == "failed")


def test_spans_that_cannot_be_written_are_counted(monkeypatch, caplog):
    b = Board()
    monkeypatch.setattr(b.store, "insert", lambda *a: (_ for _ in ()).throw(RuntimeError("full")))
    with caplog.at_level(logging.WARNING):
        with obs.span(b.store, "alone"):
            pass
        with obs.attempt(b.store, {"subject": "c", "work_id": "w", "attempts": 2}):
            for _ in range(3):
                with obs.span(b.store, "inside"):
                    pass
    assert [json.loads(r.message)["spans"] for r in caplog.records if "spans_lost" in r.message] == [1, 3]


# ---- refusals in the log ------------------------------------------------------------------------------------------------------------
def test_a_person_who_keeps_trying_is_seen_and_cannot_fill_the_log(monkeypatch):
    b = Board()
    monkeypatch.setattr(log, "_refused", {})
    for _ in range(1005):
        log.refused(b.store, "p", "GET /x", 403, "w" * 300)
    rows = b.log("auth.refused")
    assert [r["detail"]["count"] for r in rows] == [1, 10, 100, 1000] and {len(r["detail"]["why"]) for r in rows} == {200}
    b.later(hours=1), log.refused(b.store, "p", "GET /x", 403)
    assert b.log("auth.refused")[-1]["detail"]["count"] == 1 and "why" not in b.log("auth.refused")[-1]["detail"], "every hour counts from one"


# ---- the compliance sheet -------------------------------------------------------------------------------------------------------------
def test_what_the_sheet_says_of_a_service(monkeypatch):
    b = Board(on=True, off=False)
    def rows(**sheet):  # noqa: E306
        monkeypatch.setattr(Config, "compliance", lambda self: {"dependencies": {"d": sheet.pop("dep")}, **sheet})
        return {(r.get("name") or r.get("dependency")): r["status"] for r in gate.check(b.store, b.cfg)["dependencies"]}["d"]
    assert rows(dep={"cleared": True}) == "cleared" and rows(dep={"cleared": False}) == "blocked" and rows(dep={}) == "blocked" and rows(dep={"cleared": "yes"}) == "blocked"
    assert rows(dep={"cleared": False}, handles_phi=False) == "cleared" and rows(dep={"cleared": False}, handles_phi=None) == "blocked"
    assert rows(dep={"cleared": False, "feature_flag": "off"}) == "off" and rows(dep={"cleared": False, "feature_flag": "on"}) == "blocked" and rows(dep={"cleared": True, "feature_flag": "off"}) == "cleared"


# ---- grouping complaints --------------------------------------------------------------------------------------------------------------
def test_a_cluster_moves_towards_the_question_that_joined():
    b = Board()
    row = b.add("clusters", case_id="c", centroid=[1.0, 0.0], members=3, joined_by_similarity=None, open=True)
    cluster.absorb(b.store, row, [0.0, 1.0])
    now = b.store.get("clusters", row["cluster_id"])
    assert now["centroid"] == [0.94868, 0.31623] and (now["members"], now["joined_by_similarity"]) == (4, 1)
    cluster.absorb(b.store, now, [1.0, 0.0, 0.0]), cluster.absorb(b.store, now, None)
    assert b.store.get("clusters", row["cluster_id"])["centroid"] == [0.94868, 0.31623], "a vector of another length moves nothing"


def test_a_question_as_numbers_has_length_one_and_leans_on_its_rare_words():
    v = lambda q: cluster.vector(q)  # noqa: E731
    a, same, other = v("net revenue for EMEA"), v("EMEA net revenue"), v("parking spaces in Lisbon")
    assert len(a) == cluster.DIM and sum(x * x for x in a) == pytest.approx(1, abs=0.01) and any(x != round(x, 3) for x in a) and all(x == round(x, 4) for x in a)
    assert cluster.cosine(a, same) > 0.95 > 0.3 > cluster.cosine(a, other)


# ---- known problems -------------------------------------------------------------------------------------------------------------------
def test_a_question_close_to_an_open_problem_is_told_about_it():
    b = Board()
    near = b.case("act", pattern_key=privacy.key("net revenue emea month region quarter"), cause="ai_wrong")
    far = b.case("act", pattern_key="parking spaces lisbon", cause="ai_wrong")
    b.store.update("cases", {"case_id": near["case_id"]}, {"cause": "ai_wrong"}), b.store.update("cases", {"case_id": far["case_id"]}, {"cause": "ai_wrong"})
    got = living.known_issue(b.store, b.cfg, "net revenue emea month region")
    assert got["known_issue"] is True and got["case_id"] == near["case_id"] and 0.75 <= got["match"] < 1 and got["match"] == round(got["match"], 2) and got["match"] == round(got["match"], 2)
    assert living.known_issue(b.store, b.cfg, "revenue of hospitals in Spain") == {"known_issue": False}


# ---- did a fix help -------------------------------------------------------------------------------------------------------------------
def test_a_proof_without_runs_says_nothing():
    for runs in ([], [((0, 0), (3, 3))], [((1, 3), (0, 0))]):
        assert effect.proof_verdict(runs, 0) == {"verdict": "unclear", "p_value": 1.0, "gain": 0.0, "low": -1.0, "high": 1.0} and effect.more_runs(runs) is None
        assert stats.rose_together([]) == 1.0


def test_a_proof_gets_stricter_at_the_second_look():
    between = next(r for n in range(3, 30) for k in range(n) for r in [[((k, n), (n, n))]] if 0.015 < stats.rose_together(r) <= 0.02)
    assert [effect.proof_verdict(between, look)["verdict"] for look in (0, 1, 2, 7)] == ["passed", "unclear", "unclear", "unclear"]


def test_what_a_proof_reports_has_five_and_three_places():
    got = effect.proof_verdict([((1, 7), (5, 7))], 0)
    assert got["p_value"] == round(stats.rose((1, 7), (5, 7)), 5) and got["gain"] == 0.571 and -1 <= got["low"] < got["gain"] < got["high"] <= 1 and all(got[k] == round(got[k], 3) for k in ("low", "high"))


def test_a_fix_is_measured_against_questions_it_does_not_touch():
    alone = effect.fix_effect((60, 100), (10, 100), None, None)
    moved = effect.fix_effect((60, 100), (10, 100), (60, 100), (10, 100))
    still = effect.fix_effect((60, 100), (10, 100), (30, 100), (30, 100))
    assert (alone["verdict"], alone["change"], alone["controlled"]) == ("helped", -0.5, False) and moved["verdict"] == stats.INCONCLUSIVE and abs(moved["change"]) < 0.05 and moved["controlled"] is True
    assert still["verdict"] == "helped" and still["low"] <= -0.5 <= still["high"] < 0 and still["low"] < alone["low"] + 1e-9, "a comparison adds its own doubt"
    worse = effect.fix_effect((10, 100), (60, 100), None, None)
    assert worse["verdict"] == "harmed" and worse["change"] == 0.5 and worse["no_use"] is True and not alone["no_use"]
    for side in ((None, None), ((0, 0), (5, 9))):
        none = effect.fix_effect((0, 0), (3, 9), *side)
        assert (none["verdict"], none["low"], none["high"]) == (stats.INCONCLUSIVE, -1.0, 1.0)


def test_how_much_a_rare_failure_can_gain():
    """A question that fails in 4% of answers cannot gain ten points: half of its failures is what counts there."""
    got = effect.fix_effect((40, 1000), (2, 1000), None, None)
    assert got["useful"] == pytest.approx(0.02, abs=0.0005) and got["verdict"] == "helped" and effect.fix_effect((400, 1000), (2, 1000), None, None)["useful"] == 0.1


# ---- the health page ------------------------------------------------------------------------------------------------------------------
def test_intake_that_never_ran_misses_its_goal():
    b = Board()
    real = Config({**b.cfg.data, "deployment": {**b.cfg.data["deployment"], "mode": "databricks"}, "slo": {**b.cfg.data["slo"], "intake_age_minutes": 60}})
    row = lambda: next(r for r in health.targets(real, health.snapshot(b.store, real)) if r["name"].startswith("Minutes since intake"))  # noqa: E731
    assert row()["ok"] is False
    b.add("activity_log", action="intake.run", actor="intake", subject="", time=util.ago(minutes=60), detail={})
    assert row()["ok"] is True
    b.later(minutes=1)
    assert row()["ok"] is False


# ---- what moved a belief ----------------------------------------------------------------------------------------------------------------
def test_how_far_one_agent_moved_the_belief():
    beliefs = [{"step": 0, "after": "prior", "top": "a", "posterior": {"a": 0.5, "b": 0.3, "c": 0.2}}, {"step": 1, "after": "reader", "top": "b", "posterior": {"a": 0.25, "b": 0.5449, "c": 0.2051}}]
    assert exchange._shift(beliefs[0]["posterior"], beliefs[1]["posterior"]) == pytest.approx(0.25) and exchange._top(beliefs[1]) == {"cause": "b", "p": 0.545}
