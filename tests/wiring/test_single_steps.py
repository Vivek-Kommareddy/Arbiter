"""Single steps that no other test looks at, found by breaking the code at places drawn by chance (jobs/mutate.py --random).
Each test names one decision a reader of the code would call obvious, and that nothing would have noticed if it were wrong."""
import base64
import sys
import types

import pytest

from core import certified, controls, duties, erasure, living, llm, privacy, util
from core.log import set_setting, setting
from core.store import StoreError
from tests.adapter.conftest import _server, adapter, lake, workspace  # noqa: F401  (fixtures)
from tests.adapter.test_outages import ORDERS, answering  # noqa: F401

ADMIN, OTHER = "admin@example.invalid", "second@example.invalid"


def test_a_reason_is_ten_characters_of_the_persons_own():
    assert privacy.reason_given("x" * 10) == "x" * 10 and privacy.reason_given("abc", 3) == "abc"
    for text in ("x" * 9, "", None, " " * 20, "note_0123456789ab"):
        with pytest.raises(ValueError):
            privacy.reason_given(text)


def test_a_job_takes_from_the_secret_scope_only_what_the_configuration_names(monkeypatch):
    from jobs import run
    held = {"ARBITER_HASH_SALT": "salt", "arbiter_sp_reader": "id", "ARBITER_MODE": "sim", "ARBITER_CATALOG": "elsewhere", "ARBITER_SEAL_KEY": "k", "TRUE": "x"}
    asked = []

    class Secrets:
        def list_secrets(self, scope):
            return [types.SimpleNamespace(key=k) for k in held]

        def get_secret(self, scope, key):
            asked.append(key)
            return types.SimpleNamespace(value=base64.b64encode(held[key].encode()).decode())
    monkeypatch.setitem(sys.modules, "databricks", types.ModuleType("databricks"))
    monkeypatch.setitem(sys.modules, "databricks.sdk", types.SimpleNamespace(WorkspaceClient=lambda: types.SimpleNamespace(secrets=Secrets())))
    names = {"endpoints": {"somewhere_env": "ARBITER_SOMEWHERE", "model": "ARBITER_MODE", "nothing_env": None}}
    held["ARBITER_SOMEWHERE"] = "an address"
    cfg = run.Config.load().with_overrides(names)
    monkeypatch.setattr(run.Config, "load", lambda *a, **k: cfg)
    for name in [*held, "ARBITER_SP_READER"]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ARBITER_CATALOG", "main")
    monkeypatch.setenv("ARBITER_SECRET_SCOPE", "scope")
    monkeypatch.setenv("ARBITER_HASH_SALT", "set by hand")
    assert set(run.load_secrets("queue")) == {"ARBITER_SP_READER", "ARBITER_SOMEWHERE"} and set(asked) == {"arbiter_sp_reader", "ARBITER_SOMEWHERE"}
    assert run.load_secrets("seal") == ["ARBITER_SEAL_KEY"]
    for name in ("ARBITER_SP_READER", "ARBITER_SEAL_KEY", "ARBITER_SOMEWHERE"):
        monkeypatch.delenv(name, raising=False)


def test_one_person_doing_both_parts_is_logged_each_time_and_told_once(store, cfg):
    one = cfg.with_overrides({"duties": {"two_person": False}})
    for n in range(2):
        controls.set_stop(store, True, ADMIN, "Something looks wrong here")
        assert duties.request(store, "stop_release", "", {}, ADMIN, "It was a false alarm", one)["state"] == "applied"
        assert not controls.stopped(store) and store.count("activity_log", {"action": "duties.one_person", "actor": ADMIN}) == n + 1
    assert store.count("alerts", {"kind": "one_person_mode"}) == 1
    assert "false alarm" in str([a["detail"] for a in store.select("activity_log", {"action": "stop_switch.off"})]) or store.count("staff_notes"), "why it was released is on record"


def test_an_erasure_takes_one_person_off_the_list_and_leaves_the_others_waiting(store, cfg):
    set_setting(store, "privacy.to_erase", ["p_held", "p_free"], "test")
    set_setting(store, erasure.HOLD, {"people": {"p_held": {}}}, "test")
    assert erasure.held(store) == "a legal hold covers some records" and erasure.held(store, "p_free") is None and erasure.held(store, "p_held")
    assert erasure.run(store, cfg) == {"erased": 1, "waiting_for_a_hold": 1} and setting(store, "privacy.to_erase") == ["p_held"]


def test_what_was_learned_from_an_erased_question_is_forgotten_and_the_rest_kept(store, cfg):
    store.insert("turns", {"turn_id": "t1", "time": util.iso(), "person_hash": "p_1", "question": "q", "pattern_key": "gone"})
    set_setting(store, "memory.patterns", [{"domain": "d", "signatures": ["gone", "stays"]}], "test")
    erasure.erase(store, cfg, "p_1", ADMIN)
    assert setting(store, "memory.patterns") == [{"domain": "d", "signatures": ["stays"]}]


def test_a_long_list_read_in_pieces_comes_back_in_the_order_asked_for(store, monkeypatch):
    ids = [f"t{n}" for n in range(7)]
    store.insert("turns", [{"turn_id": t, "time": None if n == 3 else f"2026-01-0{9 - n}T00:00:00.000Z", "pattern_key": "ab"[n % 2]} for n, t in enumerate(ids)])
    wanted = ("time asc", "time desc", "pattern_key desc, time asc", "turn_id")
    whole = {o: [r["turn_id"] for r in store.select("turns", {"turn_id": ("in", ids)}, order=o)] for o in wanted}
    monkeypatch.setattr(type(store), "max_in", 2)
    assert {o: [r["turn_id"] for r in store.select("turns", {"turn_id": ("in", ids)}, order=o)] for o in wanted} == whole
    for bad in ("time sideways", "time asc, turn_id up"):
        with pytest.raises(StoreError):
            store.select("turns", {"turn_id": ("in", ids)}, order=bad)


def test_the_certified_view_is_asked_only_when_the_checker_had_no_figure(answering, adapter):  # noqa: F811
    q, at = "What was net revenue last month?", "2026-12-10"
    both = adapter().verify(q, at)
    assert (both.value, both.route) == (40, "genie_code"), "the checker's answer stands"
    answering.checker = lambda p: '{"value": null}'
    own = adapter().verify(q, at)
    assert own.route == "metric_view" and own.value == 100 and own.cost >= both.cost, "the checker had none: the view answers, and both are paid for"
    alone = adapter(genie_code_task=False).verify("What was the weather last month?", at)
    assert (alone.value, alone.route) == (None, "metric_view")
    neither = adapter().verify("What was the weather last month?", at)
    assert (neither.value, neither.route) == (None, "genie_code"), "no figure from either: what the checker said is the record"


def test_a_follow_up_keeps_the_grain_and_the_segment_of_the_question_before_it():
    known = {"net_revenue": certified.Metric("net_revenue", ORDERS, "net_revenue", words=["net revenue"], segments={"region": ["north", "south"]})}
    ask = lambda *qs: certified.follow([{"question": q} for q in qs], known)  # noqa: E731
    now, used = ask("What was net revenue for north last month by week?", "And this month?")
    assert used == 2 and (now.metric.name, now.window, now.segment, now.grain) == ("net_revenue", "this_month", ("region", "north"), "week")
    now, used = ask("What was net revenue last month by week?", "And this month by day?")
    assert used == 2 and now.grain == "day", "what the last question says itself wins"


def test_the_outlook_of_a_domain_rises_with_what_is_known_against_it(store, cfg):
    class Quiet:
        def changes(self, since):
            return [{"asset": "a.b.changed", "change_type": "schema"}, {"asset": "a.b.calm", "change_type": "data_update"}]
    rows = {"calm": (1.0, 0.0), "changed": (1.0, 0.0), "falling": (1.0, -0.2), "doubted": (0.0, 0.0), "better": (1.0, 0.3)}
    store.insert("asset_trust", [{"trust_id": n, "asset": f"a.b.{n}", "domain": n, "trust": t, "trend": d, "computed_at": util.iso()} for n, (t, d) in rows.items()])
    got = {r["domain"]: r for r in living.forecast(store, cfg, Quiet())}
    assert {n: r["risk"] for n, r in got.items()} == {"calm": 0.0, "better": 0.0, "changed": 0.18, "falling": 0.5, "doubted": 0.6}
    assert {n: r["level"] for n, r in got.items()} == {"calm": "low", "better": "low", "changed": "low", "falling": "medium", "doubted": "high"}


def test_free_text_in_a_models_reply_is_counted_and_never_passed_on():
    value, notes = llm._typed({"value": "num", "kind": "enum:up|down", "why": "text:5"}, {"value": 3, "kind": "up", "why": "because"})
    assert value == {"value": 3.0, "kind": "up"} and notes == ["becau"]
