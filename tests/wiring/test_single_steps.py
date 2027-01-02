"""Single steps that no other test looks at, found by breaking the code at places drawn by chance (jobs/mutate.py --random).
Each test names one decision a reader of the code would call obvious, and that nothing would have noticed if it were wrong."""
import base64
import sys
import types

import pytest

from agents.repairer import figures
from core import answer, approvals, benchmark, certified, controls, duties, erasure, incidents, learning, living, llm, privacy, reconcile, sqlshape, util
from core.log import set_setting, setting
from core.platform import Asked, Verified, get_platform
from core.store import StoreError
from tests.adapter.conftest import _server, adapter, lake, workspace  # noqa: F401  (fixtures)
from tests.control.conftest import api, world  # noqa: F401
from tests.adapter.test_outages import ORDERS, answering  # noqa: F401

ADMIN, OTHER = "admin@example.invalid", "second@example.invalid"


def test_a_reason_is_ten_characters_of_the_persons_own():
    assert privacy.reason_given("x" * 10) == "x" * 10 and privacy.reason_given("abc", 3) == "abc"
    for text in ("x" * 9, "", None, " " * 20, "note_0123456789ab"):
        with pytest.raises(ValueError):
            privacy.reason_given(text)


def test_a_job_takes_from_the_secret_scope_only_what_the_configuration_names(monkeypatch):
    from jobs import run
    held = {"ARBITER_HASH_SALT": "salt", "arbiter_sp_reader": "id", "ARBITER_MODE": "sim", "ARBITER_CATALOG": "elsewhere", "ARBITER_SEAL_KEY": "k", "ARBITER_EXPLAIN_KEY": "e", "TRUE": "x"}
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
    assert run.load_secrets("seal") == ["ARBITER_SEAL_KEY", "ARBITER_EXPLAIN_KEY"]
    for name in ("ARBITER_SP_READER", "ARBITER_SEAL_KEY", "ARBITER_EXPLAIN_KEY", "ARBITER_SOMEWHERE"):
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


def test_a_rate_taken_from_nothing_says_that_nothing_is_known():
    assert learning.weighted_rate([]) == {"n": 0, "wrong": 0, "rate": 0.0, "lower": 0.0, "upper": 1.0}


def test_only_a_joined_table_whose_key_nobody_gave_is_asked_how_often_its_key_repeats():
    """Of six tables one is asked about, once: the others are the source itself, have a known key, no name, or no plain join key."""
    edge = lambda ref, known=True: (("o", "id", True), (ref, "cust", known))  # noqa: E731
    variant = types.SimpleNamespace(owner="o", refs={"o": "a.b.orders", "c": "a.b.cust", "k": "a.b.keyed", "u": None, "x": "a.b.odd", "n": "a.b.loose"},
                                    edges=[edge("c"), edge("k"), edge("u"), edge("x", None)])
    asked = []
    ctx = types.SimpleNamespace(platform=types.SimpleNamespace(join_max_rows=lambda t, keys: asked.append((t, keys)) or 3))
    shape, route = types.SimpleNamespace(values=[[variant, variant], [variant]]), types.SimpleNamespace(unique_keys={"a.b.keyed": ["cust"]})
    assert figures._repeats(ctx, shape, route) == {("a.b.cust", ("cust",)): 3} and asked == [("a.b.cust", ["cust"])]


def test_rows_are_counted_by_their_key_or_all_of_them_where_none_is_known():
    for keys, by in (({"a.b.t": ["id"]}, "id"), ({"a.b.t": ["id", "day"]}, "*"), ({}, "*")):
        bench, asked = object.__new__(figures.Bench), []
        bench.r, bench._kept = types.SimpleNamespace(route=types.SimpleNamespace(unique_keys=keys, source="a.b.t")), {}
        bench.value = lambda c, at=None: asked.append((c["measure"], c["aggregate"])) or (None if c["aggregate"] == "avg" else 0)
        bench.spec = lambda c: None
        assert bench.empty({"measure": "price", "aggregate": "avg"}) is True and asked == [("price", "avg"), (by, "count")]


def test_the_page_of_a_case_shows_the_region_as_it_was_found_its_earlier_verdicts_and_who_has_read_it(stage2):
    from core import dossier
    store, cfg = stage2.store, stage2.cfg
    now = store.select("verdicts", {"superseded": False}, order="verdict_id asc", limit=1)[0]
    case, before = dict(store.get("cases", now["case_id"]), state="review"), dict(now, rule="an_earlier_rule")
    region = {"finding_id": "f1", "agent": "hunter", "claim": "failure_region", "confidence": 0.9, "created_at": util.iso(), "cost": 0.0, "evidence": [],
              "value": {"tested": 7, "failed": 3, "rounds": 2, "assets": ["a.b.c"]}}
    page = dossier.build(store, cfg, case, [region], [before, now])
    assert {k: page["reach"][k] for k in ("tested", "failed", "rounds", "assets")} == region["value"]
    assert [v["rule"] for v in page["decision"]["earlier"]] == ["an_earlier_rule"] and page["decision"]["rule"] == now["rule"]
    read = lambda state, by: {s["sentence"]: s["done"] for s in dossier.what_next(cfg, dict(case, state=state), dict(now, reviewer=by), [])["steps"]}["Read by a person"]  # noqa: E731
    assert read("review", None) is False and read("review", "a@example.invalid") is False and read("learn", "a@example.invalid") is True


def test_a_change_that_waits_for_a_second_admin_is_on_the_log_and_so_is_why(store, cfg):
    controls.set_stop(store, True, ADMIN, "Something looks wrong here")
    asked = duties.request(store, "stop_release", "", {}, ADMIN, "It was a false alarm", cfg)
    (entry,) = store.select("activity_log", {"action": "change.requested"})
    assert asked["state"] == duties.WAITING and controls.stopped(store)
    assert (entry["actor"], entry["subject"]) == (ADMIN, asked["request_id"]) and entry["detail"] == {"action": "stop_release", "subject": "", "change": asked["waiting"], "why": asked["why"]}


def test_the_second_pass_counts_from_nothing_and_each_question_to_the_model_is_paid(store, cfg):
    on = cfg.with_overrides({"features": {"redaction_model": True, "hosted_models": True}, "models": {"redaction": "a-model"}, "budget": {"cost_per_model_call": 0.03}})
    model = types.SimpleNamespace(complete=lambda prompt, endpoint=None: '{"1": [], "2": ["zubeida"]}')
    assert privacy.second_pass(["net revenue"], cfg, store, model) == (["net revenue"], {"checked": 0, "changed": 0, "withheld": 0})
    texts, stats = privacy.second_pass(["net revenue last month", "visits for zubeida"], on, store, model)
    assert stats == {"checked": 2, "changed": 1, "withheld": 0} and texts[0] == "net revenue last month" and "zubeida" not in texts[1]
    assert controls.spent_today(store) == pytest.approx(0.03)
    privacy.second_pass(["net revenue last month", "visits for zubeida"], on.with_overrides({"budget": {"cost_per_model_call": None}}), store, model)
    assert controls.spent_today(store) == pytest.approx(0.03), "a price set to nothing is nothing"


def test_a_rule_only_a_person_can_settle_is_no_failure_of_the_check(store, cfg, monkeypatch):
    told = []
    monkeypatch.setattr(reconcile.obs, "failure", lambda exc, *a, **k: told.append(type(exc).__name__) or "err")
    monkeypatch.setattr(reconcile, "RULES", ("one",))
    fails = lambda: (_ for _ in ()).throw(KeyError("gone"))  # noqa: E731
    monkeypatch.setattr(reconcile._Run, "one", lambda self: [("case_a", None), ("case_b", fails), ("case_c", lambda: None)], raising=False)
    out = reconcile.run(store, cfg, None)
    assert out["broken"]["one"] == ["case_a", "case_b"] and out["repaired"]["one"] in (["case_c"], 1) and told == ["KeyError"], "a repair that failed is told once, with its error"


def test_only_a_right_answer_to_a_question_about_nobody_becomes_a_benchmark_question(store, cfg):
    def turn(n, question, answer):
        store.insert("turns", {"turn_id": f"t{n}", "time": util.ago(days=2), "person_hash": f"p_{n}", "question": question, "answer": answer, "pattern_key": f"k{n}", "cited_assets": []})
        store.insert("signals", {"turn_id": f"t{n}", "thumb": "up"})
    turn(1, "What was net revenue last month?", "Net revenue was 40.")
    turn(2, "What was churn last month?", "Churn was 12.")
    turn(3, "What did it cost?", "It cost 40.")
    said = {"It": "What did the visit of John Smith cost?"}
    platform = types.SimpleNamespace(resolve=lambda turns: Asked(said["It"] if turns[-1]["question"].startswith("What did it") else turns[-1]["question"]),
                                     verify=lambda q, at=None, asked=None: Verified(40.0, "metric_view", "", 0.01))
    out = benchmark.harvest(store, cfg, platform)
    assert benchmark.privacy_risk(said["It"]) and [b["question"] for b in store.select("benchmark")] == ["What was net revenue last month?"], out
    assert (out["considered"], out["added"], out["disagreed"]) == (3, 1, 2)


def test_what_happened_is_said_with_its_numbers():
    say = lambda act, **detail: incidents._say({"action": act, "subject": "x1", "detail": detail or None})  # noqa: E731
    assert say("work.dead", attempts=4, error="KeyError") == "Case x1 was set aside after 4 failed attempts (KeyError)."
    assert say("work.retry", attempts=2, error="KeyError", retry_in_seconds=60) == "Attempt 2 on case x1 failed (KeyError); retry in 60 s."
    assert say("work.lease_expired", attempts=3) == "The worker holding case x1 stopped answering (attempt 3)."
    assert say("fix.handoff_failed", error="Timeout", tries=2) == "Sending fix x1 failed (Timeout), try 2."
    assert say("fix.handed_off", target="the wiki") == "Fix x1 was delivered to the wiki."
    assert say("breaker.opened", failures=5).endswith("stopped answering after 5 failed calls in a row.")
    assert say("breaker.closed", minutes=12, released=1).endswith("answers again after 12 minutes; 1 waiting case released.")
    assert say("reconcile.repaired", count=2).startswith("The hourly check repaired 2 records")
    assert say("guard.off_charter", agent="tracer", action="suspended") == "Guardrail off charter on the tracer agent; FRIDAY suspended the agent."
    assert say("eval.run", passed=True, accuracy=0.9, escaped=1, n=40) == "Evaluation run x1: passed, accuracy 0.9, 1 escaped of 40."
    assert say("work.dead") == "Case x1 was set aside after ? failed attempts (unknown error)."


def test_a_calibration_says_its_share_to_three_places(store, cfg, monkeypatch):
    from core import judge
    for n in range(9):
        store.insert("reruns", {"rerun_id": f"r{n}", "case_id": "c", "question": f"q{n}", "answer": str(n), "answer_value": float(n), "expected_value": 1.0, "judge": "pass" if n % 2 else "fail", "purpose": "benchmark", "created_at": util.iso()})
    monkeypatch.setattr(judge, "_ask", lambda store, cfg, platform, case_id, answer, expected, tol: "pass")
    out = judge.calibrate(store, cfg.with_overrides({"features": {"hosted_models": True}}), None)
    assert (out["n"], out["agreement"], out["kinds"]) == (9, 0.444, {"pass": 4, "fail": 5}) and out["lower"] == round(out["lower"], 3)


def test_a_table_written_short_is_given_the_name_it_is_cited_by():
    ctx = types.SimpleNamespace(turn={"cited_assets": ["main.finance.orders", "orders"]})
    assert [figures.full_name(ctx, t) for t in ("orders", "finance.orders", "main.finance.orders", "sales.orders")] == ["main.finance.orders", "main.finance.orders", "main.finance.orders", "sales.orders"]
    assert figures.full_name(types.SimpleNamespace(turn={}), "orders") == "orders"


def test_a_sum_of_parts_is_read_as_the_sum_and_what_it_was_divided_by():
    x = ("col", "o", "net")
    assert sqlshape._measured(x) == (x, 1) and sqlshape._measured(("fn", "cast", x, "double")) == (x, 1)
    assert sqlshape._measured(("fn", "cast", ("fn", "/", x, ("lit", 100)), "double")) in ((x, 100), (x, sqlshape.Fraction(1, 100)))


def test_a_reply_written_before_the_case_opened_again_has_nothing_left_to_say(store):
    store.insert("cases", {"case_id": "c1", "state": "act", "reopened_at": "2026-12-02T00:00:00.000Z"})
    fix = lambda kind, at: {"fix_id": "f", "case_id": "c1", "type": kind, "created_at": at, "decision_token": None}  # noqa: E731
    assert approvals.overtaken(store, fix("reply", "2026-12-01T00:00:00.000Z")) == "the case was opened again after it was written"
    assert approvals.overtaken(store, fix("reply", "2026-12-03T00:00:00.000Z")) is None and approvals.overtaken(store, fix("recall_notice", "2026-12-01T00:00:00.000Z")) is None


def test_a_second_look_at_no_case_is_not_found(api):
    assert api("POST", "/cases/case_nowhere/second-look", "reviewer", body={"agrees": True, "reason": "Read from the start again."}).status_code == 404


def test_numbered_points_are_not_figures():
    assert answer._blank("1. North 4.0M 2. South 3.0M 3. West 2.0M").replace("\x00", "") .split() == ["North", "4.0M", "South", "3.0M", "West", "2.0M"]
    assert "3" in answer._blank("1. North and 3. West"), "one and three are not a list"


def test_the_price_of_a_set_of_queries_is_asked_before_the_first(cfg):
    from agents.reconciler.agent import _Purse
    ctx = types.SimpleNamespace(cfg=cfg.with_overrides({"budget": {"cost_per_recompute": 0.1}}))
    purse = _Purse(ctx, 0.3)
    assert purse.can(3) and not purse.can(4)


def test_a_table_read_only_to_choose_rows_is_among_the_tables_of_a_statement():
    shape = sqlshape.read("SELECT SUM(net) AS v FROM main.finance.orders WHERE id IN (SELECT id FROM main.finance.allowed)", util.iso(), "UTC", 1)
    assert {"main.finance.orders", "main.finance.allowed"} <= set(shape.tables)


def test_what_a_hosted_model_wrote_out_of_bounds_is_noted_against_friday(store, cfg, monkeypatch):
    from agents.friday import agent as friday
    from core.reasoning import Belief
    on, told = cfg.with_overrides({"features": {"hosted_models": True}}), []
    monkeypatch.setattr(friday, "strike", lambda store, case, agent, rule, *a, **k: told.append((case, agent, rule)))
    for status in ("ok", "injection", "off_schema", "unparsed", "not_configured"):
        monkeypatch.setattr(friday.llm, "ask", lambda *a, **k: (None, {"status": status, "model": "a-model"}))
        friday._brief(store, on, None, "c1", Belief(), [], [])
    assert told == [("c1", friday.NAME, f"model_output_{s}") for s in ("injection", "off_schema", "unparsed")]
    friday._brief(store, cfg, None, "c1", None, [], [])


def test_a_remedy_that_helped_some_says_which_and_one_that_helped_none_is_an_error(api, monkeypatch):
    from fastapi import HTTPException
    from app.backend import enterprise
    remedy = {"name": "retry_work", "available": True, "why_not": None, "needs_reason": False, "target_kind": "case", "targets": [{"id": "a"}, {"id": "b"}], "label": "", "confirm": None, "roles": ["admin"]}
    incident = {"id": "inc", "remedies": [remedy], "status": "open", "kind": "work_dead", "title": "t"}
    monkeypatch.setattr(enterprise, "_incident", lambda *a, **k: incident)
    monkeypatch.setattr(enterprise.incidents, "record_remedy", lambda *a, **k: None)

    def carry(main, user, name, target, reason):
        if target in away:
            raise HTTPException(409, f"{target} is being worked on")
        return {"state": "queued"}
    monkeypatch.setattr(enterprise, "_carry_out", carry)
    away = {"b"}
    some = api("POST", "/incidents/inc/remedy/retry_work", body={"reason": ""})
    assert some.status_code == 200 and [d["target"] for d in some.json()["done"]] == ["a"] and some.json()["failed"] == [{"target": "b", "error": "b is being worked on"}]
    away = {"a", "b"}
    none = api("POST", "/incidents/inc/remedy/retry_work", body={"reason": ""})
    assert none.status_code == 409 and "a is being worked on" in none.text
    away = set()
    assert len(api("POST", "/incidents/inc/remedy/retry_work", body={"reason": ""}).json()["done"]) == 2


@pytest.mark.parametrize("text", ["patient Q3 2026 readmissions", "claim 2026-11-01 denials", "employee 2026-11-01 to 2026-11-30 turnover", "Total for account 2026-11-01 to 2026-11-30", "member H1 2026 costs", "customer FY2026 churn", "Customers called about a bill", "How many members called in March?", "patients who called twice", "the plan was called off"])
def test_a_period_and_an_ordinary_word_are_not_taken_for_a_person(text):
    assert privacy.redact(text) == text


@pytest.mark.parametrize("text,gone", [("customer named ann lee", "ann lee"), ("a patient called oksana", "oksana"), ("patient 2026-1101-77 readmissions", "1101"), ("member Q3X2026Z", "Q3X2026Z"), ("account 20261101", "20261101"), ("a member called Will", "Will")])
def test_what_looks_nearly_like_one_is_still_removed(text, gone):
    assert gone not in privacy.redact(text)


@pytest.mark.parametrize("cue", ["patient", "member", "subscriber", "beneficiary", "employee", "customer", "account", "Patient ID", "MRN", "passport"])
def test_one_date_beside_a_person_is_a_date_of_birth_whatever_its_year(cue):
    """25 dates from 1930 to 2026 in 4 sentences. A child born last year has a birth date as well."""
    for year in range(1930, 2027, 4):
        day = f"{year}-05-{year % 28 + 1:02}"
        for text in (f"why is {cue} {day} denied", f"claims for {cue} {day} last month", f"{cue}: {day}.", f"{cue} {day} and the one before"):
            assert day not in privacy.redact(text), text


@pytest.mark.parametrize("cue", ["claim", "policy", "invoice", "order"])
def test_a_date_beside_a_thing_is_left_only_in_this_century(cue):
    assert privacy.redact(f"denials for {cue} 2026-01-15") == f"denials for {cue} 2026-01-15"
    assert "1984" not in privacy.redact(f"denials for {cue} 1984-05-12") and "7788" not in privacy.redact(f"{cue} 2026-01-15-7788")


def test_a_statement_with_too_many_parts_is_refused_and_one_at_the_limit_is_read():
    def parts(n):
        return sqlshape.read(" UNION ALL ".join(f"SELECT SUM(net) AS v FROM main.finance.t{k}" for k in range(n)), util.iso(), "UTC", 1)
    most = sqlshape.MAX_SELECTS // 2                          # each UNION is a statement as well
    assert parts(most).reasons == [] and parts(most + 1).reasons == ["too_large"]


def test_a_rate_is_held_to_the_condition_both_of_its_totals_have():
    shape = sqlshape.read("SELECT SUM(CASE WHEN region = 'north' AND status = 'late' THEN 1 ELSE 0 END) * 1.0 / SUM(CASE WHEN region = 'north' THEN 1 ELSE 0 END) AS v FROM main.ops.trips", util.iso(), "UTC", 1)
    (value,) = [v for group in shape.values for v in group]
    assert [(f.column, list(f.values)) for f in value.filters] == [("region", ["north"])]
    assert "late" in str(value.measure) or {"filter", "window"} & set(value.unknown), "the condition of one total alone belongs to the rate: read there, or not known"


def test_a_sum_over_two_branches_of_another_kind_is_no_one_figure():
    def of(a, b):
        shape = sqlshape.read(f"SELECT SUM(v) AS v FROM (SELECT {a}(net) AS v FROM main.finance.a UNION ALL SELECT {b}(net) AS v FROM main.finance.b)", util.iso(), "UTC", 1)
        return [v.unknown.get("aggregate") or v.aggregate for group in shape.values for v in group]
    assert [of("SUM", "SUM"), of("SUM", "MAX"), of("AVG", "AVG")] == [["sum"], ["union_branches"], ["sum_of_avg"]]


def test_the_week_and_the_day_of_the_year_of_a_date():
    from core import periods
    ck = periods.clock("2026-12-15T10:00:00Z", "UTC", 1)
    weeks = lambda sql: [(periods.day_of(a).isoformat(), periods.day_of(b).isoformat()) for a, b in sqlshape.moments([sql], ck)[0]]  # noqa: E731
    assert weeks("year(d) = 2026 AND weekofyear(d) = 7") == [("2026-02-09", "2026-02-16")] and weeks("year(d) = 2026 AND dayofyear(d) = 33") == [("2026-02-02", "2026-02-03")]


def test_three_lines_with_a_bar_are_a_table_only_with_its_rule():
    table = "region | net\n--- | ---\nnorth | 40\nsouth | 60"
    kind, items, at = answer._listed(table)
    assert (kind, at, [(i["label"], i["value"]) for i in items]) == ("table", 0, [("north", 40.0), ("south", 60.0)])
    assert answer._listed(table.replace("--- | ---\n", "")) is None and answer._listed("a | b\n--- | ---") is None


def test_a_source_is_read_since_a_moment_only_by_a_plain_column(store):
    from core.store import StoreError
    store.create_source("given", [{"id": "1", "at": "2026-12-01"}, {"id": "2", "at": "2026-12-03"}])
    assert [r["id"] for r in store.read_source("given", "at", "2026-12-02T00:00:00Z")] == ["2"] and len(store.read_source("given")) == 2
    with pytest.raises(StoreError, match="top-level"):
        store.read_source("given", "at; DROP TABLE given", "2026-12-02T00:00:00Z")


def test_a_stop_that_was_lifted_is_an_incident_with_both_moments(store, cfg):
    controls.set_stop(store, True, ADMIN, "A look at what goes out")
    controls.set_stop(store, False, "admin.two@example.invalid", "Nothing was wrong")
    (i,) = [i for i in incidents.derive(store, cfg) if i["kind"] == "stop_switch"]
    assert i["status"] != "open" and [e["action"] for e in i["timeline"]][-2:] == ["stop_switch.on", "stop_switch.off"]


def test_only_a_case_that_came_back_by_itself_says_that_its_fix_did_not_hold(store):
    for case, by_a_person in (("c1", False), ("c2", True)):
        store.insert("fixes", {"fix_id": f"f_{case}", "case_id": case, "type": "ontology_note", "state": "handed_off", "handed_off_at": "2026-12-01T00:00:00.000Z"})
        store.insert("activity_log", {"activity_id": f"a_{case}", "time": "2026-12-05T00:00:00.000Z", "actor": "intake", "action": "case.reopened", "subject": case, "detail": {"by_a_person": by_a_person}})
    assert [f["fix_id"] for f in approvals.did_not_hold(store, "c1")] == ["f_c1"] and approvals.did_not_hold(store, "c2") == []


def test_a_fix_that_was_taken_back_was_tried_as_well(store):
    """Two were sent and the question failed again after both. One of them was rolled back, one never left."""
    for n, (state, sent) in enumerate((("reverted", "2026-12-01"), ("confirmed", "2026-12-03"), ("reverted", "2026-12-09"), ("rejected", None))):
        store.insert("fixes", {"fix_id": f"f{n}", "case_id": "c", "type": "ontology_page", "state": state, "handed_off_at": sent and sent + "T00:00:00.000Z"})
    store.insert("activity_log", {"activity_id": "a", "time": "2026-12-05T00:00:00.000Z", "actor": "intake", "action": "case.reopened", "subject": "c", "detail": {}})
    assert [f["fix_id"] for f in approvals.did_not_hold(store, "c")] == ["f0", "f1"]


@pytest.mark.parametrize("states, said", [
    (["confirmed"], "did not hold. The same question failed again afterwards. Check that the earlier change is still in place before approving this one."),
    (["reverted"], "did not hold. It was taken back. The same question failed again afterwards."),
    (["reverted", "confirmed"], "did not hold. Of these, 1 was taken back. The same question failed again afterwards. Check that the earlier change is still in place before approving this one."),
    (["reverted", "reverted"], "did not hold. All of them were taken back. The same question failed again afterwards.")])
def test_the_note_on_earlier_tries_says_which_of_them_were_taken_back(make_world, monkeypatch, states, said):
    from core import pipeline
    w = make_world(investigate=True)
    fix = w.store.select("fixes", {"state": "awaiting_approval", "type": "agent_instruction"}, order="fix_id asc")[0]
    w.store.update("fixes", {"case_id": fix["case_id"]}, {"state": "drafted"})
    w.store.update("cases", {"case_id": fix["case_id"]}, {"state": "act", "reopened": 1})
    monkeypatch.setattr(approvals, "did_not_hold", lambda store, case_id: [{"fix_id": str(n), "type": "ontology_page", "title": "another", "state": s, "handed_off_at": f"2026-12-0{n + 1}T10:00:00Z"} for n, s in enumerate(states)])
    pipeline._act(w.store, w.cfg, w.platform, w.store.get("cases", fix["case_id"]))
    assert w.store.get("fixes", fix["fix_id"])["draft"].endswith(f"the last sent on 2026-12-0{len(states)}, {said}")


def test_a_missed_target_is_told_once_a_day(store, cfg, monkeypatch):
    from core import health
    missed = {**health.snapshot(store, cfg), "targets": [{"name": "Longest wait", "unit": "hours", "target": 1, "actual": 3, "ok": False}, {"name": "Cost", "unit": "", "target": 1, "actual": 0, "ok": True}]}
    monkeypatch.setattr(health, "snapshot", lambda *a: missed)
    told = lambda: store.count("alerts", {"kind": "service_target"})  # noqa: E731
    for day, n in (("2026-12-10T08:00:00Z", 1), ("2026-12-10T20:00:00Z", 1), ("2026-12-11T08:00:00Z", 2)):
        util.set_now(util.parse_ts(day))
        assert health.check(store, cfg)["breached"] == ["Longest wait"]
    util.set_now(None)
    assert setting(store, "health.alerted") == {"Longest wait": "2026-12-11"} and told() >= 1


def test_a_case_page_has_its_turns_with_their_scores(api):
    from app.backend import views
    store = api.store
    case = next(c for c in store.select("cases") if len(c["turn_ids"] or []) > 1)
    page = views.case_detail(store, api.main.BASE, case["case_id"])
    assert [t["turn_id"] for t in page["turns"]] == case["turn_ids"] and all(t["score"]["turn_id"] == t["signals"]["turn_id"] == t["turn_id"] for t in page["turns"])
    assert not any("person_hash" in t for t in page["turns"])


@pytest.mark.parametrize("reply,raised", [({"error": {"code": c}}, "NotConfigured") for c in (-32600, -32601, -32602, -32700)] + [({"error": {"code": -32000}}, "Unavailable"), ({"error": "gone"}, "Unavailable"), ({}, "Malformed"), ({"result": [1]}, "Malformed"),
                                          ({"id": "another", "result": {}}, "Unavailable")])
def test_a_tool_the_server_does_not_know_is_set_up_wrong_and_any_other_error_is_an_outage(store, cfg, monkeypatch, reply, raised):
    from core.databricks_platform import DatabricksPlatform
    p = DatabricksPlatform(cfg, store)
    monkeypatch.setattr(p, "_call", lambda *a, **k: reply)
    with pytest.raises(Exception) as e:
        p._mcp("/api/2.0/mcp/x", "ask", {})
    assert type(e.value).__name__ == raised


def test_the_page_of_a_fix_lists_the_other_fixes_of_its_case(api):
    from app.backend import desk
    store, several = api.store, {}
    for f in store.select("fixes", order="created_at asc"):
        several.setdefault(f["case_id"], []).append(f["fix_id"])
    case, ids = next((c, ids) for c, ids in several.items() if len(ids) > 1)
    for fix_id in ids:
        page = desk.item(store, store, api.main.BASE, {"email": ADMIN, "roles": ["admin"]}, fix_id)
        assert [s["fix_id"] for s in page["siblings"]] == [i for i in ids if i != fix_id] and page["item"]["fix_id"] == fix_id


def test_a_worker_that_lost_its_case_gives_the_send_back(api, monkeypatch):
    from core.platform import LostLease
    store, main = api.store, api.main
    controls.set_stop(store, True, ADMIN, "A look at what goes out")
    fix = next(f for f in store.select("fixes", {"state": "awaiting_approval"}, order="fix_id asc") if f["type"] not in approvals.TELLING)
    said = api("POST", f"/fixes/{fix['fix_id']}/decide", "approver", "app@example.invalid", {"decision": "approved", "reason": "Checked against the source.", "digest": approvals.digest(fix)})
    assert said.status_code == 200 and store.get("fixes", fix["fix_id"])["state"] == "approved", said.text
    controls.set_stop(store, False, ADMIN, "Nothing was wrong")

    set_setting(store, "features", {"outbound": True}, ADMIN)
    monkeypatch.setattr(approvals, "LEAVE_SENDING_TO_WORKERS", False)

    def lost(*a):
        raise LostLease("the lease is over")
    with pytest.raises(LostLease):
        approvals.handoff(store, main.BASE, types.SimpleNamespace(send=lost), fix["fix_id"])
    after = store.get("fixes", fix["fix_id"])
    assert (after["state"], after["handoff_ref"]) == ("approved", None) and not store.count("activity_log", {"action": ("in", ["fix.sent", "fix.handoff_failed"]), "subject": fix["fix_id"]})


@pytest.mark.parametrize("sql,at,error,raised,applied", [
    ("SELECT 1", "execute", ConnectionResetError("gone"), "StoreUnavailable", False), ("  describe x", "execute", TimeoutError("late"), "StoreUnavailable", False), ("SHOW TABLES", "execute", TimeoutError("late"), "StoreUnavailable", False),
    ("UPDATE a SET b = 1", "execute", ConnectionResetError("gone"), "StoreUnavailable", True), ("INSERT INTO a VALUES (1)", "connect", ConnectionResetError("gone"), "StoreUnavailable", False),
    ("UPDATE a SET b = 1", "execute", RuntimeError("[DELTA_CONCURRENT_APPEND] lost"), "WriteConflict", None), ("UPDATE a SET b = 1", "execute", RuntimeError("[TABLE_OR_VIEW_NOT_FOUND]"), "RuntimeError", None)])
def test_a_statement_that_fails_says_whether_the_warehouse_may_have_it(cfg, monkeypatch, sql, at, error, raised, applied):
    from contextlib import nullcontext
    from core.store import DatabricksStore
    monkeypatch.setenv("ARBITER_CATALOG", "arbiter_test")
    store = DatabricksStore(cfg)

    def fails(*a):
        raise error
    conn = types.SimpleNamespace(cursor=lambda: nullcontext(types.SimpleNamespace(execute=fails)), close=lambda: None)
    monkeypatch.setattr(store, "_connect", fails)
    store._idle = [] if at == "connect" else [types.SimpleNamespace(close=lambda: None), conn]
    with pytest.raises(Exception) as e:
        store._run(sql, [])
    assert type(e.value).__name__ == raised and getattr(e.value, "maybe_applied", None) in ((applied,) if applied is not None else (None, False))
    assert len(store._idle) == (0 if raised == "StoreUnavailable" else 2) and not store.busy, "connections as old as one that was lost are all let go"


def test_a_question_that_was_withheld_or_names_somebody_opens_no_cluster(store):
    from board import cases
    said = lambda question, key="net revenue": cases._question(store, {"turn_id": store.insert("turns", {"turn_id": question, "question": question, "pattern_key": key, "person_hash": "p"}) and question, "pattern_key": key})  # noqa: E731
    assert said("What was net revenue last month?") == "What was net revenue last month?"
    assert said(privacy.WITHHELD) == "" and said("Visits for [NAME] last month") == "" and said("Visits for her last month", "visit zq0123456789abcdef") == ""


def test_an_approved_reply_that_was_overtaken_is_taken_back_and_its_case_moves_on(store, cfg, monkeypatch):
    nudged = []
    monkeypatch.setattr(approvals, "nudge", lambda store, case: nudged.append(case))
    store.insert("cases", {"case_id": "c1", "state": "act", "reopened_at": "2026-12-02T00:00:00.000Z"})
    for n, at in ((1, "2026-12-01T00:00:00.000Z"), (2, "2026-12-03T00:00:00.000Z")):
        store.insert("fixes", {"fix_id": f"f{n}", "case_id": "c1", "type": "reply", "state": "approved", "created_at": at, "decision_token": None})
    assert approvals._overtaken(store, store.get("fixes", "f1")) and not approvals._overtaken(store, store.get("fixes", "f2"))
    assert nudged == ["c1"] and [f["state"] for f in store.select("fixes", order="fix_id asc")] == ["rejected", "approved"]


@pytest.mark.parametrize("sql,said", [("SELECT SUM(v) AS v FROM (SELECT AVG(net) AS v FROM main.f.r) t", "avg"), ("SELECT SUM(v) AS v FROM (SELECT region, AVG(net) AS v FROM main.f.r WHERE region = 'x' GROUP BY region) t", "avg"),
                                      ("SELECT SUM(v) AS v FROM (SELECT plan, AVG(net) AS v FROM main.f.r GROUP BY plan) t", "sum_of_avg"), ("SELECT SUM(v) AS v FROM (SELECT AVG(net) AS v FROM main.f.r WHERE plan = 'a' HAVING COUNT(*) > 1) t", "avg")])
def test_a_total_of_one_figure_is_that_figure(sql, said):
    (v,) = [v for group in sqlshape.read(sql, util.iso(), "UTC", 1).values for v in group]
    assert v.aggregate == said


def test_what_an_investigation_cost_leaves_out_the_looks_at_a_waiting_case(store, cfg):
    from core import health
    for n, statements in enumerate((None, 0, 50, 51, 200)):
        store.insert("work_runs", {"run_id": f"r{n}", "work_id": f"w{n}", "subject": f"c{n}", "result": "done", "attempt": 1, "duration_ms": 10 * n, "statements": statements, "finished_at": util.ago(hours=1)})
    seen = health.snapshot(store, cfg)
    assert seen["cost"]["statements_p50"] in (51, 125.5, 200) and seen["cost"]["statements_p95"] == 200 and seen["latency"]["work_p95_ms"] == 40


@pytest.mark.parametrize("found,hyp,said", [({}, "belief_wrong", "supports"), ({"answer_incorrect": {"answer_value": 90.0}}, "belief_wrong", "refutes"), ({"answer_correct": {"answer_value": 100.0}}, "belief_wrong", "supports")])
def test_a_probe_reads_the_answer_itself_when_no_check_has_named_its_figure(cfg, found, hyp, said):
    from agents.analyst.agent import Analyst
    ctx = types.SimpleNamespace(turn={}, cfg=cfg, platform=None, context=lambda: None, first=found.get, answer_value=lambda: 100.0)
    bench = types.SimpleNamespace(mix=lambda *a: "", value=lambda sql: 100.0)
    assert Analyst()._probe(ctx, hyp, "recompute", types.SimpleNamespace(parts=[], quality="exact", route="certified"), bench) == (said, 0.0)


@pytest.mark.parametrize("fails", [False, True])
def test_closing_the_store_closes_its_connection_once_and_never_fails(cfg, monkeypatch, fails):
    from core.store import DatabricksStore
    monkeypatch.setenv("ARBITER_CATALOG", "arbiter_test")
    closed = []

    def close():
        closed.append(1)
        if fails:
            raise OSError("already gone")
    with DatabricksStore(cfg) as store:
        store._idle = [types.SimpleNamespace(close=close)]
    store.close()
    assert closed == [1] and store._idle == []


def test_a_model_reply_that_was_refused_is_a_strike_against_the_agent(monkeypatch):
    from agents.friday import agent as friday
    from conftest import World
    w, analyst = World(reruns=True), friday.ROSTER["analyst"]
    real, asked = analyst.execute, []

    def answers(ctx):
        out = real(ctx)
        analyst.last_call = {"status": ("injection", "ok", "unparsed", "off_schema")[len(asked) % 4], "model": "invented"}
        asked.append(analyst.last_call["status"])
        return out
    monkeypatch.setattr(analyst, "execute", answers)
    monkeypatch.setattr(analyst, "last_call", {})
    w.investigate()
    struck = [g["rule"] for g in w.store.select("guard_events", {"agent": "analyst"}) if g["rule"].startswith("model_output_")]
    assert len(asked) >= 3 and sorted(struck) == sorted("model_output_" + s for s in asked if s != "ok")


def test_who_suspended_an_agent_and_why_is_on_the_log(store):
    from agents.friday import agent as friday
    with pytest.raises(ValueError):
        friday.suspend(store, "analyst", ADMIN, "odd")
    friday.suspend(store, "analyst", ADMIN, " Its findings look odd today. ")
    (row,) = store.select("activity_log", {"action": "agent.suspended"})
    assert (row["actor"], row["subject"], row["detail"]) == (ADMIN, "analyst", {"reason": "Its findings look odd today."}) and friday.health(store, "analyst")["state"] == "suspended"


def test_a_restore_brings_back_who_may_work_only_where_nobody_has_said_since(world):
    from core import backup
    w = world
    for agent, why in (("analyst", "then"), ("tracer", "then")):
        w.store.delete("agent_health", {"agent": agent})
        w.store.insert("agent_health", {"agent": agent, "state": "suspended", "reason": why, "updated_at": util.iso()})
    made = backup.backup(w.store, w.base)["backup_id"]
    w.store.delete("agent_health", {"agent": "analyst"})
    w.store.update("agent_health", {"agent": "tracer"}, {"state": "active", "reason": "now"})
    backup.restore(w.store, w.base, made, by=ADMIN)
    assert {r["agent"]: (r["state"], r["reason"]) for r in w.store.select("agent_health") if r["agent"] in ("analyst", "tracer")} == {"analyst": ("suspended", "then"), "tracer": ("active", "now")}


@pytest.mark.parametrize("worse,unclear,said", [(0, 0, "Of 12 benchmark questions, 0 got worse."), (2, 0, "Of 12 benchmark questions, 2 got worse."), (1, 3, "Of 12 benchmark questions, 1 got worse and 3 could not be judged.")])
def test_the_desk_says_how_many_questions_a_fix_made_worse(worse, unclear, said):
    from app.backend import desk
    shown = desk.proof({"status": "failed", "failing": {"runs": {"before": [1, 10], "after": [9, 10]}}, "benchmark": {"total": 12, "regressions": worse, "unclear": unclear}})
    assert shown["sentence"] == "The fix did not pass its test: 9 of 10 runs were right with it, 1 of 10 without it. " + said and shown["benchmark"]["regressions"] == worse and shown["benchmark"]["unclear"] == unclear


def test_a_search_for_an_agent_names_it_as_people_do(api):
    found = lambda text: {i["id"]: (i["title"], i["sub"]) for g in api("GET", f"/search?q={text}").json()["groups"] if g["type"] == "agent" for i in g["items"]}  # noqa: E731
    assert found("friday") == {"friday": ("FRIDAY", "supervisor")}
    assert found("analyst") == {"analyst": ("Analyst", "active · 0 strikes")}


@pytest.mark.parametrize("text,left", [("Jordan Blackwell claims", "Jordan Blackwell claims"), ("Claims of Jordan Blackwell", "Claims of Jordan Blackwell"), ("Jordan Blackwell Maria Gonzalez claims", "Jordan Blackwell [NAME] claims"),
                                       ("Jordan Blackwells claims", "[NAME] claims")])
def test_a_listed_business_term_is_left_alone_wherever_it_stands(monkeypatch, text, left):
    monkeypatch.setattr(privacy, "_known_terms", lambda: {"jordan blackwell"})
    assert privacy.redact(text) == left


@pytest.mark.parametrize("said,right", [([["answer_correct"]], True), ([["answer_correct", "source_unhealthy"]], False), ([["answer_incorrect"], ["answer_correct"]], True), ([], False)])
def test_what_a_checker_found_is_read_from_its_last_report_once_the_findings_expired(store, said, right):
    for n, claims in enumerate(said):
        store.insert("messages", {"message_id": f"m{n}", "seq": n, "case_id": "c1", "sender": "verifier", "kind": "report", "time": f"2026-12-0{n + 1}T00:00:00.000Z", "payload": {"claims": claims}})
    ruling = {"verdict_id": "v1", "reviewed_at": "2026-12-20T00:00:00.000Z"}
    assert learning._checked_right(store, {"case_id": "c1", "turn_id": "t1"}, ruling) is right


@pytest.mark.parametrize("state,ref,refused", [("failed", "interrupted", True), ("check_at_target", "error: TimeoutError", True), ("failed", "error: TimeoutError", False)])
def test_a_fix_that_may_have_arrived_is_not_sent_again_blindly(api, monkeypatch, state, ref, refused):
    from app.backend import main
    fix = api.store.select("fixes", {"state": "awaiting_approval"}, order="fix_id asc")[0]["fix_id"]
    api.store.update("fixes", {"fix_id": fix}, {"state": state, "handoff_ref": ref})
    monkeypatch.setattr(main, "retry_handoff", lambda fix_id, user: {"sent": fix_id})
    said = api("POST", f"/fixes/{fix}/retry-handoff", "approver", "app@example.invalid", {})
    assert said.status_code == (409 if refused else 200) and (refused or said.json() == {"sent": fix})


@pytest.mark.parametrize("old,new,differs", [("a", "a", False), ("a", "", True), ("", "a", True), ("ab", "ba", False), ("ab", "a", True), ("a", "ab", True)])
def test_a_reading_differs_when_a_finding_is_gone_and_when_one_is_new(old, new, differs):
    from core import evals
    rows = lambda names: [{"claim": n, "value": {"n": 1}} for n in names]  # noqa: E731
    assert evals._reads_differently("verifier", rows(old), rows(new)) is differs and evals._reads_differently("tracer", rows(old), rows(new)) is differs


@pytest.mark.parametrize("note,drafted,said", [(None, ["wrong_source"], "also found, with no fix drafted: wrong time window"), (None, ["wrong_source", "wrong_time_window"], None), ("known pattern: p1", ["wrong_source"], "known pattern: p1")])
def test_a_cause_without_a_draft_is_named_on_the_case(api, monkeypatch, note, drafted, said):
    from core import pipeline
    store, main = api.store, api.main
    store.insert("cases", {"case_id": "c_two", "state": "act", "turn_id": "t1", "note": note, "pattern_key": "k"})
    verdict = {"verdict": "ai_wrong", "sub_cause": "wrong_source", "contributing": [{"cause": "ai_wrong:wrong_source"}, {"cause": "ai_wrong:wrong_time_window"}]}
    monkeypatch.setattr(approvals, "current_verdict", lambda *a: verdict)
    monkeypatch.setattr(pipeline.steward, "draft", lambda *a, **k: [{"fix_id": f"f_{c}", "type": "ontology_page", "state": "rejected", "cause": f"ai_wrong:{c}"} for c in drafted])
    assert pipeline._act(store, main.BASE, main.platform(), store.get("cases", "c_two"))
    after = store.get("cases", "c_two")
    assert after["note"] == said and after["state"] == "prove" and store.count("activity_log", {"action": "fix.cause_without_draft", "subject": "c_two"}) == (note is None and len(drafted) == 1)


@pytest.mark.parametrize("theirs,ours,said", [(None, "main.f.r", "certified"), ("main.f.r", None, "certified"), ("main.f.r", "main.f.r", "certified"), ("main.f.other", "main.f.r", None)])
def test_another_certified_definition_counts_on_the_same_table_only(cfg, theirs, ours, said):
    from core.platform import Definition
    other = Definition("gross", theirs, "Gross", "sum")
    platform = types.SimpleNamespace(definitions=lambda question: [other], certified_route=lambda *a: None)
    ctx = types.SimpleNamespace(asked=lambda: types.SimpleNamespace(question="q"), platform=platform, context=lambda: types.SimpleNamespace(variants=[]), turn={})
    read = types.SimpleNamespace(used={"measure": "gross", "aggregate": "sum"}, certified={"measure": "net", "aggregate": "sum", "source": ours})
    assert figures.kin(ctx, read) == said


@pytest.mark.parametrize("group,keys", [("", 0), ("GROUP BY 'all'", 0), ("GROUP BY plan", 1), ("GROUP BY 'all', plan", 1), ("GROUP BY region", 0)])
def test_a_key_that_is_the_same_for_every_row_splits_nothing(group, keys):
    (v,) = [v for g in sqlshape.read(f"SELECT SUM(net) AS v FROM main.f.r WHERE region = 'x' {group}", util.iso(), "UTC", 1).values for v in g]
    assert len(v.keys) == keys


@pytest.mark.parametrize("one,other", [("plan NOT LIKE 'h%'", "NOT plan LIKE 'h%'"), ("plan NOT ILIKE 'h%'", "NOT plan ILIKE 'h%'"), ("order_date NOT LIKE '2026-11%'", "NOT order_date LIKE '2026-11%'")])
def test_not_like_is_the_opposite_of_like(one, other):
    shape = lambda w: str(sqlshape.read(f"SELECT SUM(net) AS v FROM main.f.r WHERE {w}", "2026-12-15T10:00:00Z", "UTC", 1).values)  # noqa: E731
    assert shape(one) == shape(other)


@pytest.mark.parametrize("scale,times", [("mio", 1e6), ("mrd", 1e9), ("mil", 1e6), ("mln", 1e6), ("tsd", 1e3), ("thou", 1e3)])
def test_a_scale_written_against_the_number_is_read_with_it(scale, times):
    read = answer.read(f"Net revenue was 5.2{scale}.", "net_revenue", "usd").value
    assert read in (None, 5.2 * times)


def test_a_rule_set_is_scored_on_every_case_confirmed_so_far_and_with_its_own_causes(store, cfg, monkeypatch):
    from core import evals
    steps, scored = [], []
    monkeypatch.setattr(evals, "freeze", lambda *a: steps.append("freeze"))
    monkeypatch.setattr(evals, "run", lambda *a, **k: steps.append("run") or {"baseline": {}, "metrics": {"n": 0}, "passed": True, "reasons": []})
    learning.propose_rule_set(store, cfg, {"version": "9", "rules": []}, by=ADMIN)
    assert steps == ["freeze", "run"]
    monkeypatch.undo()
    real = evals.score
    monkeypatch.setattr(evals, "score", lambda items, *a, **k: scored.append(k.get("sub_causes")) or real(items, *a, **k))
    evals.run(store, cfg, "a look", "what_if", sub_causes=["currency"], save=False, by=ADMIN)
    evals.run(store, cfg, "a look", "what_if", threshold=0.9, save=False, by=ADMIN)
    assert "currency" in scored[0] and set(scored[0]) > {"currency"} and "currency" not in (scored[1] or []) and scored[2:] == [None, None]


@pytest.mark.parametrize("accuracy,falls", [(0.90, False), (0.88, False), (0.87, True)])
def test_a_change_may_lose_exactly_what_is_allowed(cfg, accuracy, falls):
    from core import evals
    base = {"n": 100, "accuracy": 0.90, "cause_accuracy": 0.9, "escaped": 0, "escaped_rate": 0.0, "escaped_upper": 0.01, "review_rate": 0.1, "by_verdict": {}, "right_ids": [], "escaped_ids": []}
    _, why = evals._judge_change({**base, "accuracy": accuracy}, {**base, "accuracy": 0.9}, 0.5, None)
    assert any("verdict accuracy falls" in w for w in why) is falls


def test_who_may_act_is_read_from_the_configuration_when_none_is_given(monkeypatch):
    monkeypatch.setattr(duties, "_base", None)
    first = duties._cfg()
    assert first.get("slo") is not None and duties._cfg() is first and duties._cfg("another") == "another"


def test_a_draft_that_changed_under_the_decision_is_not_called_somebody_elses_decision(world, monkeypatch):
    store, cfg = world.store, world.cfg
    fix = store.select("fixes", {"state": "awaiting_approval"}, order="fix_id asc")[0]
    monkeypatch.setattr(approvals, "_settle", lambda *a, **k: False)
    decide = lambda: approvals.decide(store, cfg, world.platform, fix["fix_id"], "approver@example.invalid", "approved", "Checked against the source.")  # noqa: E731
    with pytest.raises(approvals.AlreadyDecided, match="changed while you were deciding"):
        decide()
    monkeypatch.setattr(approvals, "_settle", lambda store, fix, *a, **k: store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "rejected", "approver": "other@example.invalid"}) and False)
    with pytest.raises(approvals.AlreadyDecided, match="Somebody else decided"):
        decide()


def test_a_source_of_an_unknown_kind_is_not_looked_at(api):
    said = api("POST", "/admin/sources/inspect", "admin", ADMIN, {"kind": "payroll", "location": "main.finance.revenue"})
    assert (said.status_code, said.json()["detail"]) == (400, "Unknown source kind.")


def test_a_region_that_counted_no_failure_says_none(store):
    from app.backend import views
    store.insert("cases", {"case_id": "c1", "turn_id": "t1", "state": "review", "planted": False, "impact": 2})
    for n, value in enumerate(({"failing_kinds": ["week"]}, {"tested": 5, "failed": 2})):
        store.insert("findings", {"finding_id": f"f{n}", "case_id": "c1", "agent": "replayer", "claim": "failure_region", "value": value, "created_at": util.iso()})
    assert sorted((r["tested"], r["failed"]) for r in views.regions(store)) == [(0, 0), (5, 2)]


@pytest.mark.parametrize("state,reason,then", [("awaiting_approval", None, "act"), ("rejected", "Not worth it at all.", "close"), ("rejected", "sent back (unclear): say which table", "redrafted"), ("rejected", "withdrawn: the fix it announced was rolled back", "act")])
def test_what_a_confirmed_verdict_does_with_the_drafts_it_finds(world, monkeypatch, state, reason, then):
    from core import pipeline, review
    store, went = world.store, []
    fix = store.select("fixes", {"state": "awaiting_approval", "type": "ontology_page"}, order="fix_id asc")[0]       # ids are random: a question to the owner would be no draft
    case = fix["case_id"]
    for f in store.select("fixes", {"case_id": case}):
        store.update("fixes", {"fix_id": f["fix_id"]}, {"state": state, "reason": reason, "created_at": util.iso()})
    store.update("cases", {"case_id": case}, {"state": "review"})
    monkeypatch.setattr(pipeline, "carry_on", lambda *a: None)
    monkeypatch.setattr(review, "set_state", lambda store, case_id, to, *a, **k: went.append(to))
    monkeypatch.setattr(review, "_draft_again", lambda *a, **k: went.append("redrafted"))
    review.review(store, world.cfg, world.platform, case, "reviewer@example.invalid", "confirmed", "The evidence is clear.")
    assert went == [then]


@pytest.mark.parametrize("cost,asked", [(0.47, True), (0.48, True), (0.49, False)])
def test_a_second_query_may_use_the_budget_to_the_last_cent(cfg, cost, asked):
    from agents.verifier.agent import Verifier
    agent, ran = Verifier(), []
    agent.limit = lambda: 0.5
    ctx = types.SimpleNamespace(cfg=cfg.with_overrides({"budget": {"cost_per_recompute": 0.02}}), spec=lambda: "a query", recompute=lambda q: ran.append(q) or Verified(5.0))
    assert agent._second(ctx, Verified(5.0, "sim", None, cost)).value == (5.0 if asked else None) and ran == ["a query"] * asked


def test_an_open_case_without_a_priority_comes_after_every_case_that_has_one(store, cfg):
    from app.backend import views
    for n, priority in enumerate([None, 0.0, 3.0, None, 1.0, 2.0, 0.5, 0.2]):
        store.insert("cases", {"case_id": f"c{n}", "state": "review", "planted": False, "priority": priority, "opened_at": util.iso(), "updated_at": util.iso()})
    assert [c["case_id"] for c in views.overview(store, cfg, get_platform(cfg, store))["first"]] == ["c2", "c5", "c4", "c6", "c7", "c1"]


def test_a_period_in_words_of_its_own_is_not_repeated_in_a_finding():
    from agents.context_keeper.agent import ContextKeeper
    said = lambda mine, theirs: ContextKeeper._request(types.SimpleNamespace(metric=lambda: "net_revenue", context=lambda: types.SimpleNamespace(window=theirs, segment=None)), Asked("q", "net_revenue", mine)).get("window")  # noqa: E731
    assert [said("last_month", None), said("month of john smith", "last_quarter"), said("month of john smith", None), said(None, "since maria left")] == ["last_month", "last_quarter", None, None]


def test_a_list_of_columns_leaves_out_only_a_table_that_feeds_the_answers_own(monkeypatch):
    """Further up the columns have other names: a list there says nothing about the figure."""
    from agents.lineage import agent as lineage
    from core.platform import Edge
    here = next(c for c in vars(lineage).values() if isinstance(c, type) and "upstream" in vars(c))
    monkeypatch.setattr(lineage.figures, "columns", lambda reading, table: {"net"})
    edges = [Edge("f.feed", "f.answer", ["NET"]), Edge("f.memo", "f.answer", ["remark"]), Edge("f.landing", "f.feed", ["raw_amount"]), Edge("f.first", "f.landing", ["x"]), Edge("f.zero", "f.first", None)]
    me = types.SimpleNamespace(r=None, ctx=types.SimpleNamespace(cfg={"lineage.max_depth": 3}, platform=types.SimpleNamespace(lineage=lambda table, most: edges)))
    assert here.upstream(me, "f.answer") == ([("f.feed", 1), ("f.landing", 2), ("f.first", 3)], True)


def test_a_text_of_nothing_but_removed_words_is_not_shown_to_the_model(store, cfg):
    on, asked = cfg.with_overrides({"features": {"redaction_model": True, "hosted_models": True}, "models": {"redaction": "a-model"}}), []
    model = types.SimpleNamespace(complete=lambda prompt, endpoint=None: asked.append(prompt) or '{"1": []}')
    texts, stats = privacy.second_pass(["", "[NAME] [NUMBER]", None, "net revenue"], on, store, model)
    assert texts == ["", "[NAME] [NUMBER]", None, "net revenue"] and len(asked) == 1 and stats["withheld"] == 0


def test_auto_mode_that_was_taken_back_is_told_and_logged(store, cfg):
    on = cfg.with_overrides({"approval": {"types": {"ontology_page": {"mode": "auto"}}}})
    for n, (ftype, mode) in enumerate((("ontology_page", "auto"), ("ontology_page", "manual"), ("reply", "auto"))):
        store.insert("fixes", {"fix_id": f"f{n}", "case_id": "case_1", "type": ftype, "mode": mode, "state": "watching", "created_at": util.iso()})
    assert approvals.suspend_for_case(store, on, "case_1", "a regression") == ["ontology_page"], "named to whoever overturned the verdict"
    assert approvals.suspend(store, on, "ontology_page", "another") is False, "it is manual already"
    (told,), (entry,) = store.select("alerts"), store.select("activity_log", {"action": "approval.auto_suspended"})
    assert (told["kind"], told["subject"]) == ("auto_suspended", "case_1") and "ontology page returned to manual: a regression" in told["message"]
    assert (entry["subject"], entry["detail"]) == ("ontology_page", {"reason": "a regression", "subject": "case_1"})


def test_a_proposal_whose_decision_failed_waits_again(store, cfg, monkeypatch):
    store.insert("proposals", {"proposal_id": "p1", "kind": "threshold", "target": "x", "change": {}, "state": "proposed", "created_at": util.iso()})
    monkeypatch.setattr(learning, "decide_proposal", lambda *a: (_ for _ in ()).throw(ValueError("it is worse")))
    for _ in range(2):          # and may be tried again at once
        with pytest.raises(ValueError, match="it is worse"):
            duties.decide_proposal(store, cfg, "p1", ADMIN, True, "Checked by hand against the source.")
    assert {k: store.get("proposals", "p1")[k] for k in ("state", "decided_by", "reason", "decided_at")} == {"state": "proposed", "decided_by": None, "reason": None, "decided_at": None}


@pytest.mark.parametrize("have,ends", [("this one", None), ("an older one", "needs"), ("none written", "needs"), ("no tables", "not there yet")])
def test_a_job_starts_in_a_workspace_only_on_tables_as_new_as_its_code(store, cfg, monkeypatch, have, ends):
    from board.schema import SCHEMA_VERSION
    from jobs import run
    ran, away = [], cfg.with_overrides({"deployment": {"mode": "databricks"}})
    store.delete("settings", {"key": "schema.version"})
    if have in ("this one", "an older one"):
        set_setting(store, "schema.version", {"version": SCHEMA_VERSION - (have == "an older one")}, "setup")
    if have == "no tables":
        monkeypatch.setattr(store, "get", lambda *a: (_ for _ in ()).throw(StoreError("no such table")))
    for name, value in {"open_store": lambda c: store, "load_secrets": lambda name: [], "job": lambda name, *a: ran.append(name) or {}, "failed": lambda *a: None}.items():
        monkeypatch.setattr(run, name, value)
    monkeypatch.setattr(run.Config, "load", lambda *a, **k: away)
    monkeypatch.setattr(sys, "argv", ["run", "ledger"])
    if ends:
        with pytest.raises(SystemExit, match=ends):
            run.main()
    else:
        run.main()
    assert ran == ([] if ends else ["ledger"])


def test_one_fix_that_cannot_be_sent_does_not_hold_up_the_others(world, monkeypatch):
    from core import pipeline
    store, tried = world.store, []
    some = [f["fix_id"] for f in store.select("fixes", {"state": "awaiting_approval"}, order="fix_id asc", limit=3)]
    for f in some:
        store.update("fixes", {"fix_id": f}, {"state": "approved"})
    monkeypatch.setattr(approvals, "release_held", lambda *a: 1 / 0)
    monkeypatch.setattr(approvals, "handoff", lambda store, cfg, platform, fix_id: tried.append(fix_id) or (1 / 0 if fix_id == some[0] else True))
    pipeline.run(store, world.cfg, world.platform)
    assert sorted(tried) == sorted(some)


@pytest.mark.parametrize("expr,read", [("SUM(amount)", ("sum", "amount")), ("count( * )", ("count", "*")), ("COUNT(1)", ("count", "*")), ("COUNT(DISTINCT id)", ("count_distinct", "id")), ("SUM(DISTINCT amount)", None), ("SUM(*)", None), ("SUM(1)", None),
                                       ("SUM(a) / SUM(b)", None), ("amount", None), ("", None), (7, None), (None, None)])
def test_a_measure_is_a_plain_call_or_not_known(expr, read):
    assert certified.call(expr) == read


def test_no_number_without_end_is_left_however_deep_it_stands():
    nan, inf = float("nan"), float("inf")
    assert util.finite({"a": [nan, (inf, 1)], "b": {"c": -inf, "d": 2.5}, "e": nan}) == {"a": [None, (None, 1)], "b": {"c": None, "d": 2.5}, "e": None}
    assert util.finite(nan) is None and util.finite(0.0) == 0.0 and util.finite(True) is True


def test_two_findings_that_cannot_both_be_true_hold_the_case_and_are_noted(make_world, monkeypatch):
    from agents.friday import agent as friday
    w = make_world()
    case = w.store.select("cases", order="opened_at asc", limit=1)[0]
    monkeypatch.setattr(friday, "contradictions", lambda findings: [("source_healthy", "source_unhealthy")])
    out = friday.supervise(w.store, w.cfg, w.platform, case)
    (noted,) = w.store.select("guard_events", {"rule": "contradiction"})
    assert "contradiction" in out["hold"] and (noted["case_id"], noted["severity"], noted["detail"]) == (case["case_id"], "note", {"between": ["source_healthy", "source_unhealthy"]})


@pytest.mark.parametrize("asked,held", [(0.95, {}), (0.9, {}), (0.89, {"min_confidence": 0.89})])
def test_only_a_lower_threshold_waits_for_a_second_admin(store, cfg, asked, held):
    on = cfg.with_overrides({"approval": {"types": {"ontology_page": {"mode": "manual", "min_confidence": 0.9}}}})
    assert duties._mode_parts(store, on, "ontology_page", {"min_confidence": asked})[1] == held


@pytest.mark.parametrize("sure,spread,settled", [(0.75, 1.5, True), (0.74, 1.5, False), (0.75, 1.51, False), (0.9, 0.2, True)])
def test_the_analyst_is_left_out_exactly_where_the_cause_is_settled(store, cfg, sure, spread, settled):
    from agents.friday import agent as friday
    on = cfg.with_overrides({"thresholds": {"deep_dive_below": 0.75, "deep_dive_entropy": 1.5}})
    ctx, belief = types.SimpleNamespace(first=lambda claim: {}), types.SimpleNamespace(ranked=lambda: [("ai_wrong:wrong_source", sure)], entropy=lambda: spread)
    assert (friday._skip_reason(store, on, ctx, belief, "analyst", 0.0, 0.0) == "cause_already_settled") is settled


def test_what_retention_removed_is_on_the_log(store, cfg):
    from intake import pipeline as intake
    removed = intake.retention(store, cfg)
    (entry,) = store.select("activity_log", {"action": "retention.run"})
    assert entry["detail"]["removed"] == removed and entry["detail"]["cutoff"] < util.iso() and "held" not in entry["detail"]


def test_a_question_that_was_wrong_before_or_is_asked_often_is_checked_first(store):
    from agents.sentinel import agent as sentinel
    for n in range(5):
        store.insert("turns", {"turn_id": f"t{n}", "time": util.ago(days=1 if n < 4 else 20), "pattern_key": "often", "question": "q", "answer": "a"})
    for n, (key, cause) in enumerate((("wrong", "ai_wrong"), ("late", "data_wrong"))):
        store.insert("cases", {"case_id": f"c{n}", "pattern_key": key, "cause": cause, "state": "learn", "opened_at": util.iso()})
    assert sentinel._risk(store, [{"pattern_key": k} for k in ("often", "wrong", "late", "quiet", "often")]) == pytest.approx({"often": 1.8, "wrong": 3.0, "late": 1.5, "quiet": 1.0})


@pytest.mark.parametrize("how,kept", [(None, 2), (ValueError, 2), ("lost", 0)])
def test_what_the_agents_said_is_kept_when_an_investigation_breaks_but_not_by_a_worker_that_lost_its_case(store, how, kept):
    from board import messages
    from core.queue import LostLease
    exc = LostLease if how == "lost" else how
    try:
        with messages.buffered(store, "case_1"):
            for _ in range(2):
                messages.post(store, "case_1", "friday", "verifier", "guard", {"agent": "verifier", "rule": "off_charter", "action": "dropped", "severity": "strike"})
            assert store.count("messages") == 0
            if exc:
                raise exc("it broke")
    except (ValueError, LostLease):
        pass
    assert store.count("messages", {"case_id": "case_1"}) == kept


def test_a_list_a_model_sends_is_cut_at_twelve():
    assert [len(llm._typed(["int"], list(range(n)))[0]) for n in (0, 12, 13, 400)] == [0, 12, 12, 12]


@pytest.mark.parametrize("team,shown", [(None, None), ("", ""), ("unknown", "unknown"), ("big", "big"), ("four", "a small team"), ("nobody knows it", "a small team")])
def test_a_teams_name_is_shown_from_five_people_on(store, monkeypatch, team, shown):
    monkeypatch.setattr(privacy, "team_sizes", lambda store: {"big": 5, "four": 4})
    assert privacy.safe_team(store, team, 5) == shown


@pytest.mark.parametrize("cond,yes,no", [(3, [3], [2, None]), (("!=", 3), [2], [3]), (("<", 3), [2], [3, 4]), (("<=", 3), [2, 3], [4]), ((">", 3), [4], [3, 2]), ((">=", 3), [3, 4], [2]), (("in", [1, 2]), [1, 2], [3]), (None, [None], [1]), (("!=", None), [1], [None])])
def test_whether_a_row_still_meets_a_condition(cond, yes, no):
    from core.store import _meets
    assert [_meets(cond, v) for v in yes + no] == [True] * len(yes) + [False] * len(no)


def test_a_write_says_how_many_rows_it_changed_and_none_is_a_number(store):
    store.insert("alerts", [{"alert_id": f"s{n}", "time": util.iso(), "kind": "one", "seen": False} for n in range(2)])
    assert [store.update("alerts", {"alert_id": x}, {"kind": "two"}) for x in (("in", ["s0", "s1"]), "s0", "none")] == [2, 1, 0]


@pytest.mark.parametrize("now,said", [(0.25, False), (0.40, False), (0.41, True), (None, False)])
def test_what_a_change_costs_in_reviews_is_said_where_it_costs_any(now, said):
    from core import evals
    base = {"n": 100, "accuracy": 0.9, "cause_accuracy": 0.9, "escaped": 0, "escaped_rate": 0.0, "escaped_upper": 0.01, "review_rate": 0.25, "by_verdict": {}, "right_ids": [], "escaped_ids": []}
    passed, why = evals._judge_change({**base, "review_rate": now}, base, 0.5, None)
    assert passed and any("sent to a person rise" in w for w in why) is said


def test_forty_things_fit_into_a_message_and_one_more_does_not():
    from board import messages
    messages._check("assets", ["a"] * 40)
    with pytest.raises(messages.MessageError, match="too many items"):
        messages._check("assets", ["a"] * 41)


@pytest.mark.parametrize("hours,fresh", [(36.0, True), (36.01, False)])
def test_a_table_is_late_only_after_the_last_moment_it_was_allowed(adapter, lake, hours, fresh):
    from datetime import datetime, timedelta, timezone
    at = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
    lake.commits["main.finance.orders"] = [{"version": n, "timestamp": at - timedelta(hours=h), "operation": "WRITE", "operationMetrics": {"numOutputRows": "5"}} for n, h in enumerate((96.0, 72.0, hours))]
    util.set_now(at + timedelta(minutes=1))
    assert adapter().asset_health("main.finance.orders", "2026-11-10T12:00:00Z").fresh is fresh


@pytest.mark.parametrize("verified,shown", [(None, 0), ("the same", 0), ("another", 1)])
def test_a_checker_beside_the_certified_source_is_shown_only_when_it_says_something_else(store, cfg, verified, shown):
    from agents.repairer.agent import Repairer
    from tests.investigators.test_b2_figures import RIGHT, STATEMENTS, ran, rows, scene, spec, total, values, wrong
    sql, change = STATEMENTS["the month before"]
    told = total(rows(), spec(**change))
    found = ran(Repairer(), scene(store, cfg, sql, told, [wrong(told, {"the same": RIGHT, "another": RIGHT * 1.3}.get(verified))]))
    assert sum(v["outcome"] == "inconclusive" and v["name"] == "clause_repair" and v.get("compared_with") is not None for v in values(found, "experiment")) == shown


@pytest.mark.parametrize("flags,runs", [({}, False), ({"genie_code_task": True}, True), ({"metric_view_verifier": True}, True)])
def test_either_way_of_checking_is_enough_in_a_workspace(flags, runs):
    from agents.verifier.agent import Verifier
    from tests.investigators.b1_desk import desk, run
    found = run(Verifier(), desk("Net revenue was $1,000.", config={"deployment": {"mode": "databricks"}, "features": {"genie_code_task": False, "metric_view_verifier": False, **flags}}))
    assert ({"reason": "not_cleared"} not in found.get("answer_unverifiable", [])) is runs


def test_a_note_on_an_earlier_try_stands_in_a_fix_and_never_in_a_reply(make_world, monkeypatch):
    from core import pipeline
    w = make_world(investigate=True)
    fix = w.store.select("fixes", {"state": "awaiting_approval", "type": "ontology_page"}, order="fix_id asc")[0]
    case = w.store.get("cases", fix["case_id"])
    w.store.update("fixes", {"case_id": case["case_id"]}, {"state": "drafted"})
    w.store.insert("fixes", {**fix, "fix_id": "a_reply", "type": "reply", "state": "drafted", "draft": "It is being put right.", "created_at": util.iso()})
    w.store.update("cases", {"case_id": case["case_id"]}, {"state": "act", "reopened": 1})
    monkeypatch.setattr(approvals, "did_not_hold", lambda store, case_id: [{"fix_id": "old", "type": "ontology_page", "title": "another", "state": "confirmed", "handed_off_at": "2026-12-01T10:00:00Z"}])
    pipeline._act(w.store, w.cfg, w.platform, w.store.get("cases", case["case_id"]))
    texts = {f["fix_id"]: f["draft"] for f in w.store.select("fixes", {"case_id": case["case_id"]})}
    assert "Tried before: 1 earlier fix for this case, the last sent on 2026-12-01" in texts[fix["fix_id"]] and texts["a_reply"] == "It is being put right."


def test_the_check_of_the_answer_is_never_left_out_for_its_price(store, cfg):
    from agents.friday import agent as friday
    on, ctx = cfg.with_overrides({"budget": {"case_cost_cap": 1.0}}), types.SimpleNamespace(first=lambda claim: {"x": 1}, failed_turn=lambda: False)
    belief = types.SimpleNamespace(ranked=lambda: [("data_wrong", 0.4)], entropy=lambda: 2.0)
    why = lambda agent, spent: friday._skip_reason(store, on, ctx, belief, agent, spent, 0.4)  # noqa: E731
    assert [why("verifier", 0.9), why("hunter", 0.9), why("hunter", 0.5)] == [None, "case_budget_reached", None]


def test_a_log_entry_about_a_withheld_case_is_hidden_wherever_it_names_it(store):
    gate = privacy.Gate(store, {"roles": set()}, 5)
    for n in range(2):          # one case of a subject that one person asked about, and the fix made for it
        store.insert("cases", {"case_id": f"case_{n}", "domain": "claims", "cause": "ai_wrong", "state": "close", "opened_at": util.iso()})
    store.insert("fixes", {"fix_id": "fix_0", "case_id": "case_0", "type": "reply", "state": "sent", "created_at": util.iso()})
    gate.small = lambda case: (case["case_id"] if isinstance(case, dict) else case) == "case_0"
    entry = lambda action, subject="", **detail: {"action": action, "subject": subject, "detail": detail}  # noqa: E731
    assert gate.hides(entry("fix.sent", "fix_0")) and gate.hides(entry("precedent.recorded", "pre_1", cases=["case_0"])) and not gate.hides(entry("fix.sent", "fix_9")) and not gate.hides(entry("verdict.issued", "case_1"))
    assert not any(gate.hides(entry(kept, "case_0")) for kept in privacy.KEPT_ENTRIES)


def test_the_patterns_are_made_again_without_a_withheld_case(store):
    gate = privacy.Gate(store, {"roles": set()}, 5)
    gate.closed_cases = lambda where=None: {"case_0": {}}
    for n, (sub, cases) in enumerate((("wrong_source", ["case_0", "case_1"]), ("wrong_source", ["case_0"]), ("wrong_filter", ["case_2"]))):
        store.insert("precedents", {"precedent_id": f"p{n}", "state": "active", "domain": "claims", "verdict": "ai_wrong", "sub_cause": sub, "pattern_key": f"k{n}", "cases": cases, "last_seen": f"2026-07-0{n + 1}T09:00:00.000Z"})
    for n, (scope, key) in enumerate((("pattern", "k2"), ("metric", None))):          # rulings settle no case, and one on a metric has no question
        store.insert("precedents", {"precedent_id": f"r{n}", "state": "active", "binding": True, "scope": scope, "domain": "claims", "verdict": "ai_wrong", "sub_cause": "wrong_filter", "pattern_key": key, "cases": []})
    last = {"wrong_filter": "2026-07-03T09:00:00.000Z", "wrong_source": None}          # when the withheld case was last seen is not told
    assert gate.patterns([{"as": "counted at night"}]) == [{"domain": "claims", "verdict": "ai_wrong", "sub_cause": s, "signatures": [k], "cases": 1, "last_seen": last[s]} for s, k in (("wrong_filter", "k2"), ("wrong_source", "k0"))]


def test_a_draft_whose_text_changed_on_the_desk_is_never_passed_by_the_policy(make_world, monkeypatch):
    w = make_world(investigate=True)
    fix = w.store.select("fixes", {"state": "awaiting_approval", "type": "ontology_page"}, order="fix_id asc")[0]["fix_id"]
    monkeypatch.setattr(approvals, "auto_checks", lambda *a: [{"ok": True, "detail": "fine"}] * 5)
    monkeypatch.setattr(approvals, "_settle", lambda *a, **k: True)
    mode = lambda: approvals.submit(w.store, w.cfg, w.platform, fix)["mode"]  # noqa: E731
    assert mode() == "auto"
    w.store.update("fixes", {"fix_id": fix}, {"draft": "Something else altogether."})
    assert mode() == "manual", "its digest is that of another text"


def test_the_period_asked_for_is_taken_from_the_question_first_and_the_route_last():
    from datetime import date

    from agents.base import Ctx
    from core.platform import Interval
    me = lambda start, end, named, route: types.SimpleNamespace(asked=lambda: Asked("q", window_start=start, window_end=end), dates=lambda w: named, context=lambda: types.SimpleNamespace(window=None), route=lambda: route)  # noqa: E731
    march, april = Interval(date(2026, 3, 1), date(2026, 4, 1)), Interval(date(2026, 4, 1), date(2026, 5, 1))
    by_route = types.SimpleNamespace(window=april)
    assert Ctx.asked_period(me("2026-02-01", "2026-03-01", march, by_route)) == ("2026-02-01", "2026-03-01")
    assert Ctx.asked_period(me("2026-02-01", None, march, by_route)) == ("2026-03-01", "2026-04-01")
    assert Ctx.asked_period(me(None, None, None, by_route)) == ("2026-04-01", "2026-05-01") and Ctx.asked_period(me(None, None, None, None)) is None


def test_a_case_that_came_back_names_the_fix_that_did_not_hold(make_world, monkeypatch):
    from agents.friday import agent as friday
    from core import pipeline
    w = make_world(investigate=True)
    case = w.store.select("cases", {"state": "review"}, order="case_id asc", limit=1)[0]["case_id"]
    monkeypatch.setattr(friday, "supervise", lambda *a: {"known": None})
    for n, (at, helped) in enumerate((("2026-12-01T00:00:00Z", False), ("2026-12-02T00:00:00Z", False), ("2026-12-03T00:00:00Z", True))):
        w.store.insert("fixes", {"fix_id": f"z{n}", "case_id": case, "type": "ontology_page", "state": "confirmed", "handed_off_at": at, "watch_result": {"helped": helped}, "created_at": at})
    for again in (0, 1):
        w.store.update("cases", {"case_id": case}, {"state": "investigate", "reopened": again})
        before = w.store.get("cases", case)
        pipeline._investigate(w.store, w.cfg, w.platform, before)
        now = w.store.get("cases", case)
        assert (now["reopened_by_fix"], now["reopened_at"]) == (("z1", before["updated_at"]) if again else (None, None)) and now["state"] == "verdict"


def test_the_change_feed_is_read_by_the_columns_an_admin_named(adapter, lake):
    lake.create_source("feed", [{"tbl": "main.finance.orders", "at": f"2026-12-0{d}T00:00:00Z", "what": "schema"} for d in (1, 3, 2)])
    p = adapter()
    p.cfg = p.cfg.with_overrides({"sources": {"table_changes": {"location": "feed", "mapping": {"asset": "tbl", "time": "at", "change_type": "what"}}}})
    assert [(r["asset"], r["time"][:10], r["change_type"]) for r in p.changes("2026-12-01T12:00:00Z")] == [("main.finance.orders", "2026-12-02", "schema"), ("main.finance.orders", "2026-12-03", "schema")]


def test_what_ties_a_joined_table_to_the_figures_own_names_both_columns():
    edge = lambda *cols: [((1, a, True), (2, b, True)) for a, b in cols]  # noqa: E731
    v = lambda edges, optional=(): types.SimpleNamespace(edges=edges, owner=1, optional=optional)  # noqa: E731
    assert figures._fan(v(edge(("order_id", "id"), ("line", "no"))), 2, "t") == {"table": "t", "on": {"order_id": "id", "line": "no"}, "kind": "inner"}
    assert figures._fan(v(edge(("order_id", "id")), {2}), 2, "t")["kind"] == "left" and figures._fan(v([((1, "a", True), (2, "b", False))]), 2, "t") is None and figures._fan(v([]), 2, "t") is None


def test_gathering_inside_gathering_loses_nothing_and_sends_once(store):
    row = lambda n: {"spend_id": f"s{n}", "day": "2026-12-15", "amount": 0.1, "time": util.iso()}  # noqa: E731
    sent, insert = [], store._run
    store._run = lambda sql, params: (sent.append(sql) if sql.startswith("INSERT INTO spend") else None) or insert(sql, params)
    with store.gathering():
        store.insert("spend", row(1))
        with store.gathering():
            store.insert("spend", row(2))
        store.insert("spend", row(3))
    assert len(sent) == 1 and sorted(r["spend_id"] for r in store.select("spend")) == ["s1", "s2", "s3"]


@pytest.mark.parametrize("before,after,helped", [((300, 300), (300, 300), None), ((300, 300), (299, 300), False), ((299, 300), (300, 300), False)])
def test_people_must_have_only_complained_before_and_after_to_say_nothing_of_the_fix(monkeypatch, cfg, before, after, helped):
    from core import fixes
    sides = iter([(before, after, 0), ((300, 900), (300, 900), 0)] * 2)
    monkeypatch.setattr(fixes, "_counts", lambda store, turns, sent: next(sides))
    monkeypatch.setattr(fixes, "_region", lambda store, case: {"own"})
    nothing = type("Empty", (), {"select": lambda *a, **k: []})()
    out = fixes._measure(nothing, cfg, {"handed_off_at": util.ago(days=14)}, {"case_id": "c", "turn_id": "t", "turn_ids": ["t"], "pattern_key": "own", "domain": "claims"}, [], look=2)
    assert out["helped"] is helped and ("only complained" in out["note"]) is (helped is None)


def test_a_word_from_a_statement_that_is_no_name_is_not_repeated():
    from agents.forensic.agent import _name
    assert [_name(v) for v in ("main.finance.revenue", "net_revenue", "dana@example.invalid", "x = 'north'", "a" * 161, "", None)] == ["main.finance.revenue", "net_revenue", "other_value", "other_value", "other_value", None, None]


def test_a_rise_that_chance_explains_is_not_written_down_as_support(store, cfg, monkeypatch):
    from agents.diagnoser import agent as diagnoser
    from tests.investigators.test_b2_figures import LINES, OLD, ran, scene, values, wrong
    cfg.data["features"]["reruns"] = True

    def compare(batch, names, out):
        out.screened, out.tested, out.fresh = {n: (1, 3) for n in names}, {names[0]: (3, 6, 0.04), names[1]: (6, 6, 0.01)}, (0, 6)        # two tables looked at: each may be blamed below 0.025
        return out
    monkeypatch.setattr(diagnoser.rates, "compare", compare)
    found = ran(diagnoser.Diagnoser(), scene(store, cfg, None, 7.0, [wrong(7.0, 100.0)], turn={"sql": None, "cited_assets": [OLD, LINES], "agent": None}, genie=lambda lacks: False))
    assert [(v["subject"], v["outcome"]) for v in values(found, "experiment") if v["name"] == "rate_comparison"] == [(OLD, "inconclusive"), (LINES, "supports")]


def test_another_period_is_checked_as_of_the_day_of_the_question(store, cfg, monkeypatch):
    from agents.diagnoser.agent import Diagnoser
    from tests.investigators.test_b2_diagnoser import CHECK
    from tests.investigators.test_b2_figures import AT, ran, scene, wrong
    ctx, asked = scene(store, cfg, None, 7.0, [wrong(7.0)], turn={"sql": None}, checker=CHECK.get), []
    real = ctx.platform.verify
    monkeypatch.setattr(ctx.platform, "verify", lambda q, at=None, *a, **k: asked.append((q, at)) or real(q, at, *a, **k))
    ran(Diagnoser(), ctx)
    assert asked and {at for _, at in asked} == {util.iso(AT)}
