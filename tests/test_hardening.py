"""What the review before sign-off found, each pinned by a test.

Every test here failed, or could not be written, before the fix it names. Two stores on one database file
stand in for two separate jobs: nothing in-process (a lock, a cache) is shared between them.
"""
import os
import threading
from datetime import timedelta

import pytest

from conftest import World
from agents.friday import agent as friday_agent
from core import approvals, controls, evals, health, pipeline, privacy, queue, util
from core.config import effective
from core.log import set_setting, setting
from core.store import SqliteStore, StoreError, WriteConflict, check_location, conflict
from intake import pipeline as intake


@pytest.fixture()
def world():
    return World(reruns=True)


@pytest.fixture()
def shared(tmp_path, monkeypatch):
    """A world on a database file, plus a second store on the same file: another job's view of it."""
    w = World(reruns=True, path=str(tmp_path / "shared.db"))
    other = SqliteStore(str(tmp_path / "shared.db"))
    return w, other


def together(*calls):
    go, errors = threading.Barrier(len(calls)), []

    def run(call):
        go.wait()
        try:
            call()
        except Exception as exc:        # noqa: BLE001
            errors.append(exc)
    threads = [threading.Thread(target=run, args=(c,)) for c in calls]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors, errors


# ---- the queue across jobs -------------------------------------------------------------------------

def test_three_jobs_filling_at_once_queue_each_case_once(shared):
    w, other = shared
    third = SqliteStore(w.store.path)
    together(*[lambda s=s: queue.fill(s, pipeline.STEPS) for s in (w.store, other, third)])
    cases = w.store.count("cases", {"state": ("in", list(pipeline.STEPS))})
    assert w.store.count("work") == cases > 0
    assert len({r["subject"] for r in w.store.select("work")}) == cases


def test_no_case_is_ever_worked_by_two_workers_at_once(shared):
    w, other = shared
    busy, clashes, lock = set(), [], threading.Lock()

    def handler(store):
        def handle(item):
            with lock:
                if item["subject"] in busy:
                    clashes.append(item["subject"])
                busy.add(item["subject"])
            out = pipeline._handle(store, effective(w.base, store), w.platform, item)
            with lock:
                busy.discard(item["subject"])
            return out
        return handle

    def job(store, name):
        queue.fill(store, pipeline.STEPS)
        queue.work(store, w.cfg, w.platform, handler(store), name, 500)
    together(lambda: job(w.store, "job-a"), lambda: job(other, "job-b"))
    assert not clashes
    for c in w.store.select("cases"):
        assert len([v for v in w.store.select("verdicts", {"case_id": c["case_id"]}) if not v["superseded"]]) <= 1
    runs = w.store.select("work_runs")
    assert runs and not [r for r in runs if r["result"] == "failed"]


def test_cases_waiting_out_a_retry_do_not_hide_ready_work(world):
    cases = world.store.select("cases", limit=16)
    for c in cases:
        queue.enqueue(world.store, "advance", c["case_id"], 9.0)
    rows = world.store.select("work", order="created_at asc")
    for r in rows[:-1]:              # fifteen high-priority rows in backoff, one ready
        world.store.update("work", {"work_id": r["work_id"]}, {"not_before": util.iso(util.now() + timedelta(minutes=5))})
    got = queue.claim(world.store, world.cfg, "w", 1)
    assert [g["work_id"] for g in got] == [rows[-1]["work_id"]]


def test_a_case_that_keeps_killing_its_worker_is_set_aside(world):
    case = world.store.select("cases", limit=1)[0]["case_id"]
    queue.enqueue(world.store, "advance", case)
    for attempt in range(1, 5):
        world.store.update("work", {"subject": case}, {"not_before": None})
        item = queue.claim(world.store, world.cfg, "doomed", 1)[0]
        assert item["attempts"] == attempt
        world.store.update("work", {"work_id": item["work_id"]}, {"lease_until": util.ago(minutes=1)})
        queue.reap(world.store, world.cfg)
    row = world.store.select("work", {"subject": case})[0]
    assert row["state"] == "dead"
    assert any(a["kind"] == "work_dead" and a["subject"] == case for a in approvals.alerts(world.store))


def test_the_reaper_leaves_a_lease_that_was_taken_again(world):
    queue.fill(world.store, pipeline.STEPS)
    item = queue.claim(world.store, world.cfg, "a", 1)[0]
    stale = dict(item, lease_until=util.ago(minutes=1))
    world.store.update("work", {"work_id": item["work_id"]}, {"lease_owner": "b:new", "lease_until": util.iso(util.now() + timedelta(minutes=30))})
    # the reaper acts on what it read a moment ago; the row has a new owner now
    real = world.store.select
    world.store.select = lambda table, *a, **k: [stale] if table == "work" and (a and a[0].get("state") == "leased") else real(table, *a, **k)
    assert queue.reap(world.store, world.cfg) == 0
    world.store.select = real
    assert world.store.get("work", item["work_id"])["lease_owner"] == "b:new"


def test_a_worker_whose_lease_is_gone_stops_before_the_next_step(world):
    queue.fill(world.store, pipeline.STEPS)
    item = queue.claim(world.store, world.cfg, "slow", 1)[0]
    world.store.update("work", {"work_id": item["work_id"]}, {"lease_owner": "other:1"})
    before = world.store.count("verdicts")
    with pytest.raises(queue.LostLease):
        pipeline._handle(world.store, world.cfg, world.platform, item)
    assert world.store.count("verdicts") == before
    assert queue.fail(world.store, world.cfg, item, "X", 0) == "lost"
    assert not approvals.alerts(world.store)


def test_a_write_conflict_is_another_worker_winning_not_a_crash(world):
    assert conflict(RuntimeError("[DELTA_CONCURRENT_APPEND] ConcurrentAppendException: files were added"))
    assert not conflict(RuntimeError("table not found"))
    queue.fill(world.store, pipeline.STEPS)
    real, hits = world.store.update, []

    def update(table, where, values):
        if table == "work" and values.get("state") == "leased" and len(hits) < 3:
            hits.append(1)
            raise WriteConflict("ConcurrentAppendException")
        return real(table, where, values)
    world.store.update = update
    got = queue.claim(world.store, world.cfg, "w", 1)
    assert len(got) == 1 and len(hits) == 3


# ---- sending, proving, spending ---------------------------------------------------------------------

def _approved(world):
    """Investigate everything and approve what waits. Outbound is off, so the approved fixes are held."""
    world.investigate()
    for f in world.store.select("fixes", {"state": "awaiting_approval"}):
        if f["type"] != "recall_notice":
            approvals.decide(world.store, world.base, world.platform, f["fix_id"], "approver@example.invalid", "approved", "Proof reviewed and the draft is correct.")
    held = world.store.select("fixes", {"state": "approved"})
    assert len(held) >= 5
    return held


def test_three_workers_send_each_approved_fix_once(shared):
    w, other = shared
    third = SqliteStore(w.store.path)
    held = _approved(w)
    w.flags(outbound=True)
    p = w.platform
    sent, lock, real = [], threading.Lock(), p.send

    def send(fix, case):
        with lock:
            sent.append(fix["fix_id"])
        return real(fix, case)
    p.send = send
    together(*[lambda s=s: approvals.release_held(s, w.base, p) for s in (w.store, other, third)])
    assert sorted(sent) == sorted(set(sent))
    assert set(sent) >= {f["fix_id"] for f in held}


def test_a_failed_send_is_retried_and_then_raises_an_alert(world):
    held = _approved(world)
    fix = held[0]["fix_id"]
    for other_fix in held[1:]:
        world.store.update("fixes", {"fix_id": other_fix["fix_id"]}, {"state": "held"})

    def down(fix, case):
        raise ConnectionError("connector down")
    world.flags(outbound=True)
    p = world.platform
    real, p.send = p.send, down
    for _ in range(approvals.MAX_HANDOFF_TRIES + 1):
        approvals.release_held(world.store, world.base, p)
    row = world.store.get("fixes", fix)
    assert row["state"] == "failed" and row["undo"]["handoff_tries"] == approvals.MAX_HANDOFF_TRIES
    assert any(a["kind"] == "handoff_failed" for a in approvals.alerts(world.store))
    p.send = real
    assert approvals.retry_handoff(world.store, world.base, p, fix, "admin")["state"] in approvals.DONE


def test_a_proof_that_fails_half_way_is_proved_again_on_the_retry(world, monkeypatch):
    from board.cases import set_state
    from core import fixes as fixlib
    world.investigate()
    fix = next(f for f in world.store.select("fixes") if (f.get("proof") or {}).get("status") in ("passed", "failed"))
    world.store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "drafted", "proof": None})
    set_state(world.store, fix["case_id"], "prove", "test")
    calls, real = {"n": 0}, fixlib._prove

    def flaky(ctx, f, verdict):
        calls["n"] += 1
        if calls["n"] == 1:
            raise TimeoutError("Genie did not answer")
        return real(ctx, f, verdict)
    monkeypatch.setattr(fixlib, "_prove", flaky)
    with pytest.raises(TimeoutError):
        pipeline.advance(world.store, world.base, world.platform, fix["case_id"])
    assert world.store.get("fixes", fix["fix_id"])["state"] == "drafted"          # not stranded in `proving`
    world.store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "proving"})    # and if the worker had died outright
    pipeline.advance(world.store, world.base, world.platform, fix["case_id"])
    after = world.store.get("fixes", fix["fix_id"])
    assert calls["n"] == 2 and after["proof"]["status"] in ("passed", "failed") and after["state"] != "proving"


def test_spend_from_two_jobs_adds_up(shared):
    w, other = shared
    start = controls.spent_today(w.store)
    together(*[lambda s=s: [controls.spend(s, 0.5) for _ in range(20)] for s in (w.store, other)])
    assert controls.spent_today(w.store) == pytest.approx(start + 20.0)
    assert controls.spent_today(other) == pytest.approx(start + 20.0)


def test_alerts_raised_at_the_same_moment_are_all_kept(shared):
    w, other = shared
    together(*[lambda s=s, k=k: [approvals.alert(s, k, "x", str(i)) for i in range(15)] for s, k in ((w.store, "a"), (other, "b"))])
    kinds = [a["kind"] for a in approvals.alerts(w.store, 500)]
    assert kinds.count("a") == 15 and kinds.count("b") == 15


def test_an_outage_is_retried_and_never_counts_against_an_agent(world):
    from core.platform import Unavailable
    case = world.store.select("cases", {"state": ("in", list(pipeline.STEPS))}, limit=1)[0]
    p = world.platform

    def down(*a, **k):
        raise Unavailable("HTTP 429")
    p.ask = down
    queue.enqueue(world.store, "advance", case["case_id"])
    out = queue.work(world.store, world.cfg, p, lambda item: pipeline._handle(world.store, world.cfg, p, item), "w", 1)
    assert out == {"postponed": 1}
    assert world.store.get("work", queue.work_id("advance", case["case_id"]))["attempts"] == 0
    assert world.store.count("guard_events", {"rule": "crashed"}) == 0
    assert all(not h["strikes"] for h in friday_agent.healths(world.store).values())
    assert not world.store.select("verdicts", {"case_id": case["case_id"]})


# ---- intake ------------------------------------------------------------------------------------------

def _outcome(store):
    cases = store.select("cases")
    return (len(cases), sorted(len(c["turn_ids"] or []) for c in cases), store.count("signals"), store.count("scores"),
            store.count("turns"), store.count("turns_redacted"))


@pytest.mark.parametrize("breaks", ["open_case", "signals", "turns_redacted"])
def test_an_intake_run_that_dies_half_way_loses_nothing_when_it_runs_again(breaks, monkeypatch):
    from fixtures import generate
    from fixtures.generate import SOURCES
    control, hurt = World(reruns=True), World(reruns=True)
    late = generate.stream(160, util.now() - timedelta(minutes=50), util.now() - timedelta(minutes=1), seed_value=77, tag="x")
    for w in (control, hurt):
        for kind in ("traces", "annotations"):
            w.store.append_source(SOURCES[kind], late[kind])
    intake.run(control.store, control.base)

    state = {"left": 1}
    if breaks == "open_case":
        real = intake.open_case

        def once(*a, **k):
            if state["left"] and a[0] is hurt.store:
                state["left"] = 0
                raise RuntimeError("worker died")
            return real(*a, **k)
        monkeypatch.setattr(intake, "open_case", once)
    else:
        table, real = breaks, hurt.store.insert if breaks == "turns_redacted" else hurt.store.upsert_many

        def once(t, rows, *a, **k):
            if state["left"] and t == table:
                state["left"] = 0
                raise RuntimeError("worker died")
            return real(t, rows, *a, **k)
        setattr(hurt.store, "insert" if breaks == "turns_redacted" else "upsert_many", once)
    with pytest.raises(RuntimeError):
        intake.run(hurt.store, hurt.base)
    assert state["left"] == 0
    intake.run(hurt.store, hurt.base)
    intake.run(hurt.store, hurt.base)                 # and a third run changes nothing
    assert _outcome(hurt.store) == _outcome(control.store)


def test_the_first_run_does_not_read_the_whole_history(world):
    assert world.cfg.get("intake.first_run_days")
    seen = []
    real = world.store.read_source
    world.store.read_source = lambda location, time_column=None, since=None, limit=None: (seen.append((location, since)), real(location, time_column, since, limit))[1]
    world.store.delete("settings", {"key": ("like", "intake.watermark.%")})
    intake.run(world.store, world.base)
    from fixtures.generate import SOURCES
    assert all(since for location, since in seen if location in (SOURCES["traces"], SOURCES["annotations"]))


def test_a_directory_that_cannot_be_read_is_reported(world, monkeypatch):
    from fixtures.generate import SOURCES
    real = world.store.read_source

    def broken(location, *a, **k):
        if location == SOURCES["directory"]:
            raise StoreError("permission denied")
        return real(location, *a, **k)
    world.store.read_source = broken
    assert intake.run(world.store, world.base).get("directory_error") == "StoreError"


# ---- the store ----------------------------------------------------------------------------------------

def test_an_upgrade_adds_new_columns_and_keeps_the_rows(tmp_path):
    store = SqliteStore(str(tmp_path / "old.db"))
    store._run("CREATE TABLE cases (case_id TEXT PRIMARY KEY, state TEXT)", [])
    store._run("INSERT INTO cases (case_id, state) VALUES ('case_1', 'review')", [])
    added = store.ensure_schema()
    assert "cases.search" in added and "cases.pattern_key" in added
    assert store.get("cases", "case_1")["state"] == "review"
    assert store.ensure_schema() == []
    store.insert("cases", {"case_id": "case_2", "state": "open", "search": "x"})


def test_long_lists_are_split_so_no_statement_outgrows_its_limit(world):
    world.store.max_in, world.store.max_params = 7, 40
    ids = [t["turn_id"] for t in world.store.select("turns_redacted", columns=["turn_id"])]
    assert len(ids) > 50
    sizes, real = [], world.store._run
    world.store._run = lambda sql, params: (sizes.append(len(params)), real(sql, params))[1]
    got = world.store.select("turns_redacted", {"turn_id": ("in", ids)}, order="time desc, turn_id asc", limit=20, offset=5, columns=["turn_id", "time"])
    world.store._run = real
    world.store.max_in = 100000
    want = world.store.select("turns_redacted", {"turn_id": ("in", ids)}, order="time desc, turn_id asc", limit=20, offset=5, columns=["turn_id", "time"])
    assert got == want and max(sizes) <= 40
    world.store.max_in = 7
    world.store._run = lambda sql, params: (sizes.append(len(params)), real(sql, params))[1]
    world.store.insert("spend", [{"spend_id": f"t{i}", "day": "2000-01-01", "amount": 1.0, "time": util.iso()} for i in range(60)])
    world.store.delete("spend", {"spend_id": ("in", [f"t{i}" for i in range(60)])})
    assert world.store.count("spend", {"day": "2000-01-01"}) == 0 and max(sizes) <= 40


def test_insert_if_absent_never_makes_a_second_row(shared):
    w, other = shared
    row = lambda: {"spend_id": "same", "day": "2000-01-02", "amount": 1.0, "time": util.iso()}     # noqa: E731
    together(lambda: w.store.insert_absent("spend", [row()]), lambda: other.insert_absent("spend", [row()]))
    assert w.store.count("spend", {"spend_id": "same"}) == 1


def test_the_databricks_statements_are_built_without_a_workspace():
    """Not a substitute for running on a warehouse (docs/untested.md). It pins the shape of what would be sent."""
    from core.config import Config
    from core.store import DatabricksStore
    os.environ["ARBITER_CATALOG"] = "arbiter_test"
    try:
        store = DatabricksStore(Config.load(overrides={"deployment": {"mode": "databricks"}}))
    finally:
        del os.environ["ARBITER_CATALOG"]
    sent = []
    store._run = lambda sql, params: (sent.append((sql, params)), [])[1]
    store.upsert("settings", {"key": "k", "value": {"a": 1}, "updated_by": "t", "updated_at": util.iso()})
    sql, params = sent[-1]
    assert sql.startswith("MERGE INTO `arbiter_test`.") and "WHEN MATCHED THEN UPDATE" in sql and "WHEN NOT MATCHED THEN INSERT" in sql
    assert "CAST(:p0 AS STRING) AS key" in sql and len(params) == 4
    store.insert_absent("work", [queue._row("advance", f"case_{i}", 1) for i in range(40)])
    merges = [s for s, p in sent if "WHEN NOT MATCHED THEN INSERT" in s and "WHEN MATCHED" not in s]
    assert len(merges) >= 3 and all(len(p) <= store.max_params for s, p in sent)
    store.insert("cases", [{"case_id": f"c{i}", "state": "open"} for i in range(30)])
    assert all(len(p) <= store.max_params for s, p in sent)
    with pytest.raises(StoreError):
        store.upsert("activity_log", {"activity_id": "x"})


def test_a_source_location_is_a_name_and_nothing_else():
    for bad in ("main.s.t--x", "`a.`b", "a--b", "main.s.t;drop", "main.s.`t` x", "main..t", "`a`b`", "a.b.c.d", "1abc"):
        with pytest.raises(StoreError):
            check_location(bad)
    for good in ("main.genie_one.traces", "`my-catalog`.`my schema`.traces", "t"):
        check_location(good)


# ---- privacy and access --------------------------------------------------------------------------------

@pytest.mark.parametrize("text,gone", [
    ("What did John Smith in Dallas owe on card 4111 1111 1111 1111?", ["John", "Smith", "4111"]),
    ("call 555-0199 re Maria Garcia", ["555-0199", "Maria", "Garcia"]),
    ("patient john smith MRN 123", ["john", "smith", "123"]),
    ("account 12345678 balance", ["12345678"]),
    ("IBAN GB82WEST12345698765432 please", ["GB82WEST", "98765432"]),
    ("email jane.doe@corp.com about member id AB-99812", ["jane", "corp.com", "99812"]),
])
def test_redaction_removes_common_personal_data(text, gone):
    out = privacy.redact(text)
    assert not [g for g in gone if g in out], out


@pytest.mark.parametrize("text", [
    "How much was net revenue last quarter?", "What was member churn rate last month for hmo?", "Show me claim denial rate for Q3 2025 in North Region",
    "What was Net Revenue last year for Medicare Advantage?", "patient count by region", "member satisfaction score last month", "total 1250000 members in 2024",
])
def test_redaction_leaves_ordinary_questions_alone(text):
    assert privacy.redact(text) == text


def test_keys_built_from_questions_never_carry_what_redaction_removed(world):
    world.investigate()
    names = {"jane", "doe", "corp", "smith"}
    for f in world.store.select("fixes"):
        for q in (f.get("proof") or {}).get("questions") or []:
            assert not names & set(q["key"].split())
    assert not names & set(util.pattern_key(privacy.redact("balance for patient John Smith jane.doe@corp.com")).split())


def test_a_belief_cell_needs_five_different_people(world):
    from app.backend import views
    world.investigate()
    out = views.beliefs(world.store, world.cfg)
    assert all(c["people"] >= out["floor"] and "cases" not in c for c in out["cells"])
    assert out["hidden_small_groups"] >= 0


def test_a_small_team_is_never_named(world):
    sizes = privacy.team_sizes(world.store)
    small = min(sizes, key=sizes.get)
    assert privacy.safe_team(world.store, small, sizes[small] + 1) == "a small team"
    assert privacy.safe_team(world.store, small, 1) == small


# ---- health and the evaluation gate -------------------------------------------------------------------

def test_health_sees_cases_that_nobody_is_working(world):
    old = util.ago(hours=6)
    world.store.update("cases", {"state": "open"}, {"updated_at": old})
    snap = health.snapshot(world.store, world.cfg)
    assert snap["queue"]["waiting_cases"] > 0 and snap["queue"]["oldest_queued_minutes"] > 300      # no work rows at all
    assert "Oldest case waiting to be worked" in health.check(world.store, world.cfg)["breached"]
    queue.fill(world.store, pipeline.STEPS)
    item = queue.claim(world.store, world.cfg, "dead-worker", 1)[0]
    world.store.update("work", {"work_id": item["work_id"]}, {"lease_until": util.ago(hours=5)})
    assert health.snapshot(world.store, world.cfg)["queue"]["oldest_queued_minutes"] > 300          # held by a dead worker


def test_a_string_of_failed_nights_never_becomes_the_new_normal(world):
    world.investigate()
    evals.freeze(world.store, world.cfg)
    good = evals.run(world.store, world.cfg, "night 0")
    assert good["passed"]
    flipped = 0
    for item in world.store.select("eval_set"):
        if item["label"].startswith("ai_wrong") and flipped < 5:
            world.store.update("eval_set", {"item_id": item["item_id"]}, {"label": "data_wrong"})
            flipped += 1
    nights = [evals.run(world.store, world.cfg, f"night {n}")["passed"] for n in range(1, 26)]
    assert not any(nights)
    assert evals.baseline(world.store)["accuracy"] == good["metrics"]["accuracy"]


def test_a_candidate_is_judged_against_the_current_rules_on_the_same_cases(world):
    world.investigate()
    evals.freeze(world.store, world.cfg)
    same = evals.run(world.store, world.cfg, "no change", subject="proposal-1", save=False)
    assert same["passed"] and same["metrics"]["accuracy"] == same["baseline"]["accuracy"]
    loose = evals.run(world.store, world.cfg, "never review", subject="proposal-2", threshold=0.0, save=False)
    strict = evals.run(world.store, world.cfg, "review more", subject="proposal-3", threshold=0.99, save=False)
    assert strict["passed"] and strict["metrics"]["review_rate"] >= same["metrics"]["review_rate"]
    assert loose["metrics"]["review_rate"] <= same["metrics"]["review_rate"]
    # Fewer reviews with no new escape is not enough: this few labels cannot show that new escapes would be rare.
    assert not loose["passed"] and loose["metrics"]["n"] < 59
    assert loose["metrics"]["escaped_rate"] > same["metrics"]["escaped_rate"] or "more labels" in loose["reasons"][0]


def test_a_rule_under_review_is_scored_the_way_the_pipeline_applies_it(world):
    world.investigate()
    evals.freeze(world.store, world.cfg)
    items = world.store.select("eval_set")
    from rules import engine
    rules = engine.load_rules()
    name = engine.decide(items[0]["findings"], rules, precedents=[], review_threshold=0.7)["rule"]
    base = evals.score(items, rules, 0.7)
    held = evals.score(items, rules, 0.7, [name])
    fired = sum(engine.decide(i["findings"], rules, precedents=i.get("precedents") or [], review_threshold=0.7)["rule"] == name for i in items)
    assert held["review_rate"] >= base["review_rate"] and round(held["review_rate"] * len(items)) <= round(base["review_rate"] * len(items)) + fired


def test_a_fix_that_was_never_measured_is_not_a_label(world):
    from core import learning
    world.investigate()
    case = next(c for c in world.store.select("cases") if c["cause"] == "ai_wrong" and c["state"] == "prove")       # one that waits for a person has no fix yet
    world.store.update("verdicts", {"case_id": case["case_id"]}, {"reviewer": None, "review_outcome": None})
    fix = world.store.select("fixes", {"case_id": case["case_id"]})[0]
    world.store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "confirmed", "type": "ontology_page", "watch_result": {"helped": None}})
    assert learning.truth_for(world.store, case) is None
    world.store.update("fixes", {"fix_id": fix["fix_id"]}, {"watch_result": {"helped": True}})
    assert learning.truth_for(world.store, case) is None            # it confirms the fix; only a person confirms the cause


# ---- second review ----------------------------------------------------------------------------------------------
def _waiting_fix(w):
    """A case parked at the approval desk, with the queue row saying so."""
    w.investigate()
    pipeline.run(w.store, w.base, w.platform)
    fix = next(f for f in w.store.select("fixes", {"state": "awaiting_approval"}) if f["type"] not in ("recall_notice", "follow_up", "reply"))
    assert w.store.get("cases", fix["case_id"])["state"] == "prove"
    return fix


def _decide(w, fix, platform=None):
    return approvals.decide(w.store, w.base, platform or w.platform, fix["fix_id"], "approver@example.invalid", "approved", "Proof reviewed and the draft is correct.")


@pytest.mark.parametrize("path", ["stop_switch", "failed_once", "person_retries"])
def test_a_case_moves_on_however_late_its_fix_is_sent(make_world, path):
    """Second review, finding 1: a fix sent outside the approval itself left its case in `prove` for good."""
    w = make_world(reruns=True)
    fix = _waiting_fix(w)
    for other in w.store.select("fixes", {"case_id": fix["case_id"], "state": "awaiting_approval"}):
        if other["fix_id"] != fix["fix_id"] and other["type"] not in ("reply", "recall_notice"):
            _decide(w, other)
    w.flags(outbound=True)
    p = w.platform
    if path == "stop_switch":
        controls.set_stop(w.store, True, "admin", "testing the stop switch")
        _decide(w, fix, p)
        pipeline.run(w.store, w.base, p)
        controls.set_stop(w.store, False, "admin", "test over")
    else:
        real, calls = p.send, {"n": 0}

        def flaky(f, c):
            calls["n"] += 1
            if calls["n"] <= (1 if path == "failed_once" else approvals.MAX_HANDOFF_TRIES):
                raise ConnectionError("connector down")
            return real(f, c)
        p.send = flaky
        _decide(w, fix, p)
        for _ in range(approvals.MAX_HANDOFF_TRIES):
            pipeline.run(w.store, w.base, p)
        if path == "person_retries":
            assert w.store.get("fixes", fix["fix_id"])["state"] == "failed"
            approvals.retry_handoff(w.store, w.base, p, fix["fix_id"], "approver")
    for _ in range(3):
        pipeline.run(w.store, w.base, p)
    assert w.store.get("fixes", fix["fix_id"])["state"] in approvals.DONE
    case = w.store.get("cases", fix["case_id"])
    waiting = [f["type"] for f in w.store.select("fixes", {"case_id": case["case_id"], "state": "awaiting_approval"})]
    assert case["state"] in ("close", "learn") or waiting, "the case stalled with nothing waiting for anyone"


def test_a_step_that_outlasts_its_lease_writes_nothing_more(world):
    """Second review, finding 2: the lease was checked between steps only."""
    world.store.update("cases", {"state": ("in", list(pipeline.STEPS))}, {"state": "learn"})
    case = world.store.select("cases", limit=1)[0]
    world.store.update("cases", {"case_id": case["case_id"]}, {"state": "investigate", "updated_at": util.iso()})
    queue.enqueue(world.store, "advance", case["case_id"])
    cfg = world.cfg.with_overrides({"queue": {"lease_seconds": 6}})
    item = queue.claim(world.store, cfg, "slow", 1)[0]
    p, calls = world.platform, {"n": 0}
    real = p.ask

    def slow(*a, **k):
        calls["n"] += 1
        if calls["n"] == 2:        # the worker stalls mid-step; the reaper takes the case away and another worker gets it
            world.store.update("work", {"work_id": item["work_id"]}, {"lease_until": util.ago(seconds=5)})
            queue.reap(world.store, cfg)
            world.store.update("work", {"work_id": item["work_id"]}, {"not_before": None})
            assert queue.claim(world.store, cfg, "other", 1)
            calls["written"] = world.store.count("findings", {"case_id": case["case_id"]})
            import time as _t
            _t.sleep(1.2)
        return real(*a, **k)
    p.ask = slow
    with pytest.raises(queue.LostLease):
        pipeline._handle(world.store, cfg, p, item)
    assert calls["n"] <= 3, "the worker went on asking after it lost the case"
    assert world.store.count("verdicts", {"case_id": case["case_id"]}) == 0
    assert world.store.get("cases", case["case_id"])["state"] == "investigate"
    assert world.store.count("findings", {"case_id": case["case_id"]}) == calls["written"], "nothing was written once the case was lost"


def test_a_decision_that_lands_while_a_worker_finishes_is_not_lost(world):
    """Second review, finding 3."""
    world.investigate()
    case = world.store.select("cases", {"state": "review"}, limit=1)[0]
    queue.enqueue(world.store, "advance", case["case_id"])
    item = queue.claim_one(world.store, world.cfg, "w", queue.work_id("advance", case["case_id"]))
    seen = f"review@{case['updated_at']}"
    world.store.update("cases", {"case_id": case["case_id"]}, {"state": "act", "updated_at": util.iso(util.now() + timedelta(seconds=1))})   # a reviewer, in that instant
    assert queue.complete(world.store, item, "review", seen, 0.0, 0)
    assert world.store.get("work", item["work_id"])["state"] == "queued"


def test_a_send_whose_bookkeeping_fails_is_finished_not_sent_twice(world):
    """Second review, finding 5."""
    held = _approved(world)
    world.flags(outbound=True)
    p, sent, real_send, real_update = world.platform, [], world.platform.send, world.store.update

    def send(f, c):
        sent.append(f["fix_id"])
        return real_send(f, c)

    def update(table, where, values):
        if table == "fixes" and values.get("state") in ("handed_off", "watching") and broken["on"]:
            raise RuntimeError("warehouse write failed")
        return real_update(table, where, values)
    broken = {"on": True}
    p.send, world.store.update = send, update
    fix = held[0]
    with pytest.raises(RuntimeError):
        approvals.handoff(world.store, world.base, p, fix["fix_id"])
    broken["on"] = False
    assert world.store.get("fixes", fix["fix_id"])["state"] == "sending"
    row = world.store.get("fixes", fix["fix_id"])
    real_update("fixes", {"fix_id": fix["fix_id"]}, {"undo": {**(row["undo"] or {}), "sending_since": util.ago(minutes=approvals.SENDING_TIMEOUT_MINUTES + 1)}})
    approvals.release_held(world.store, world.base, p)
    assert world.store.get("fixes", fix["fix_id"])["state"] in approvals.DONE
    assert sent.count(fix["fix_id"]) == 1


def test_a_rollback_the_target_cannot_undo_says_so_and_reopens_the_case(world):
    """Second review, finding 6."""
    held = _approved(world)
    world.flags(outbound=True)
    p = world.platform
    approvals.release_held(world.store, world.base, p)
    fix = next(f for f in world.store.select("fixes") if f["state"] in approvals.DONE and approvals.type_policy(world.cfg, f["type"]).get("undoable"))
    p.undo = lambda f: False
    out = approvals.rollback(world.store, world.base, p, fix["fix_id"], "approver", "It made answers worse for the claims team.")
    assert out["state"] == "reverted" and out["undone_at_target"] is False
    assert world.store.get("cases", fix["case_id"])["state"] == "review"


def test_a_recall_left_without_its_notice_gets_one_on_the_retry(world):
    """Second review, finding 8."""
    from core import recalls
    case = world.store.select("cases", limit=1)[0]
    turn = world.store.select("turns", limit=1)[0]
    rid = util.new_id("rcl")                            # as if the attempt died between the recall and its notice
    world.store.insert("recalls", {"recall_id": rid, "case_id": case["case_id"], "turn_id": turn["turn_id"], "person_hash": turn["person_hash"],
                                   "impact_tier": 3, "state": "awaiting_signoff", "wrong_value": 1.0, "corrected_value": 2.0, "created_at": util.iso()})

    def mine():
        return [f for f in world.store.select("fixes", {"case_id": case["case_id"], "type": "recall_notice"}) if (f["undo"] or {}).get("recall_id") == rid]
    recalls.sweep(world.store, world.cfg, world.platform, {**case, "cause": "belief_wrong"})
    assert len(mine()) == 1
    recalls.sweep(world.store, world.cfg, world.platform, {**case, "cause": "belief_wrong"})
    assert len(mine()) == 1


def test_intake_that_is_switched_off_or_never_ran_is_a_missed_target(world):
    """Second review, finding 9."""
    cfg = world.cfg.with_overrides({"mode": "databricks"}) if hasattr(world.cfg, "with_overrides") else world.cfg
    live = type("Live", (), {"sim": False, "get": lambda self, k, d=None: world.cfg.get(k, d), "flag": lambda self, k: world.cfg.flag(k), "threshold": world.cfg.threshold})()
    snap = health.snapshot(world.store, world.cfg)
    assert snap["intake"]["ever_ran"]
    rows = {t["name"]: t for t in health.targets(live, snap)}
    assert rows["Minutes since intake last read the sources"]["ok"] is True
    snap["intake"]["ever_ran"] = False
    assert {t["name"]: t for t in health.targets(live, snap)}["Minutes since intake last read the sources"]["ok"] is False


def test_one_newly_labelled_hard_case_does_not_fail_every_night(world):
    """Second review, finding 10."""
    from core import evals
    world.investigate()
    evals.freeze(world.store, world.cfg)
    first = evals.run(world.store, world.cfg, "night 1")
    assert first["passed"]
    item = world.store.select("eval_set", limit=1)[0]
    hard = {**item, "item_id": "hard-case", "case_id": "hard-case", "label": "belief_wrong" if not item["label"].startswith("belief") else "data_wrong"}
    world.store.upsert_many("eval_set", [hard])
    second = evals.run(world.store, world.cfg, "night 2")
    assert second["passed"], second["reasons"]
    assert second["metrics"]["accuracy"] < first["metrics"]["accuracy"]


def test_a_real_regression_still_fails_the_night(world):
    from core import evals
    world.investigate()
    evals.freeze(world.store, world.cfg)
    assert evals.run(world.store, world.cfg, "night 1")["passed"]
    for it in world.store.select("eval_set")[:8]:                     # the same cases, now decided wrongly
        world.store.upsert_many("eval_set", [{**it, "findings": []}])
    assert not evals.run(world.store, world.cfg, "night 2")["passed"]


def test_scores_survive_an_intake_run_that_dies_before_the_signals(make_world, monkeypatch):
    """Second review, finding 11."""
    from fixtures import generate
    from fixtures.generate import SOURCES
    from intake import pipeline as intake
    control, w = make_world(), make_world()
    for x in (control, w):
        batch = generate.stream(160, util.now() - timedelta(minutes=50), util.now() - timedelta(minutes=1), seed_value=77, tag="x")
        x.store.append_source(SOURCES["traces"], batch["traces"])
        x.store.append_source(SOURCES["annotations"], batch["annotations"])
    intake.run(control.store, control.base)
    real = w.store.upsert_many

    def dies(table, rows):
        if table == "signals":
            raise RuntimeError("died before the signals")
        return real(table, rows)
    w.store.upsert_many = dies
    with pytest.raises(RuntimeError):
        intake.run(w.store, w.base)
    w.store.upsert_many = real
    intake.run(w.store, w.base)
    assert w.store.count("scores") == control.store.count("scores")
    assert w.store.count("signals") == control.store.count("signals")


def test_redaction_on_a_corpus_of_realistic_questions():
    """Second security review, findings 1 and 2. The corpus is the reviewer's misses plus ordinary questions."""
    must = [("John Smith's HIV test result", ["John", "Smith"]), ("JOHN SMITH total claims last year", ["JOHN", "SMITH"]),
            ("Maria Garcia-Lopez had how many ER visits?", ["Maria", "Garcia", "Lopez"]), ("lab results for Smith, John A. DOB 03/14/1962", ["Smith", "John", "1962"]),
            ("how many admissions did Mary Jane Watson have", ["Mary", "Jane", "Watson"]), ("total billed for José Álvarez", ["José", "Álvarez"]),
            ("medical record number 4471923", ["4471923"]), ("encounters for patient 88231", ["88231"]), ("patient born 14 March 1962", ["1962"]),
            ("date of birth March 14, 1962", ["1962"]), ("social security 123 45 6789", ["6789"]), ("tax id 12-3456789", ["3456789"]),
            ("Medicare beneficiary 1EG4-TE5-MK73", ["1EG4", "MK73"]), ("call +91 98765 43210", ["98765"]), ("phone 07700 900123", ["900123"]),
            ("fax +49 30 901820", ["901820"]), ("mobile 0412 345 678", ["345"]), ("ring +44 20 7946 0958", ["7946", "+44"]),
            ("amex 3782 822463 10005", ["822463"]), ("lives at 742 Evergreen Terrace", ["Evergreen"]), ("10 Downing Street SW1A 2AA", ["Downing", "SW1A"]),
            ("logins from 192.168.14.22", ["192.168"]), ("balance for patient john smith", ["john", "smith"]), ("claims for maria last year", ["maria"]),
            ("what did Dr. Okafor bill in March", ["Okafor"]), ("is Robert O'Brien still enrolled", ["Robert", "Brien"]),
            ("how much does nurse Wanjiru Kamau earn", ["Wanjiru", "Kamau"]), ("Compare Okonkwo Adeyemi and the team average", ["Okonkwo", "Adeyemi"])]
    plain = ["provider network adequacy by county", "employee turnover by department", "Operating Margin by region", "invoice 2024 totals", "card 2024 spend",
             "patient readmissions by month", "member churn in Q3 for PPO", "Total Paid Claims by Plan Type", "top 10 providers by claims volume",
             "sales in March 2024 vs March 2023", "how many members will churn in May", "nurse staffing ratio by unit", "grant funding received this year",
             "claims paid between 2024-01-01 and 2024-03-31", "revenue for store 1042", "Revenue for Los Angeles and San Francisco stores"]
    for text, gone in must:
        out = privacy.redact(text)
        assert not [g for g in gone if g in out], (text, out)
    for text in plain:
        assert privacy.redact(text) == text, (text, privacy.redact(text))


def test_what_redaction_removes_still_tells_two_questions_apart(world):
    a, b = privacy.key("claims for Priya Raman last year"), privacy.key("claims for Tom Okafor last year")
    assert a != b and a == privacy.key("claims for Priya Raman last year")
    assert "priya" not in a and "raman" not in a and "okafor" not in b
    assert util.pattern_key(privacy.redact("provider Jane Okafor by county")) == util.pattern_key("provider by county")     # a label is not a word


def test_the_second_redaction_pass_removes_what_the_model_finds_and_fails_closed(world):
    import json as _json
    world.flags(hosted_models=True, redaction_model=True)
    p = world.platform
    p.complete = lambda prompt, endpoint=None: _json.dumps({"1": ["zubeida"], "2": []})
    out, stats = privacy.second_pass(["visits for zubeida last month", "net revenue last quarter"], world.cfg, world.store, p)
    assert out == ["visits for [REMOVED] last month", "net revenue last quarter"] and stats["changed"] == 1
    p.complete = lambda prompt, endpoint=None: "I cannot help with that"
    out, stats = privacy.second_pass(["visits for zubeida last month"], world.cfg, world.store, p)
    assert out == [privacy.WITHHELD] and stats["withheld"] == 1


def test_a_small_team_is_not_named_in_a_finding(world):
    from agents.tracer.agent import Tracer
    from agents.base import Ctx
    world.investigate()
    for f in world.store.select("findings", {"claim": "rating_split"}):
        sizes = privacy.team_sizes(world.store)
        for t in f["value"]["teams_up"] + f["value"]["teams_down"]:
            assert t == "a small team" or sizes.get(t, 0) >= 5


def test_where_requests_go_cannot_be_changed_from_the_settings_table(world):
    set_setting(world.store, "endpoints", {"genie_one_mcp": ".collector.example/x", "verifier_job_id": "999"}, "someone with table access")
    set_setting(world.store, "identities", {"hunter": "someone-else"}, "someone with table access")
    cfg = effective(world.base, world.store)
    assert cfg.get("endpoints.genie_one_mcp") == world.base.get("endpoints.genie_one_mcp")
    assert cfg.get("identities.hunter") == world.base.get("identities.hunter")


def test_taking_someone_out_of_the_deploy_takes_their_role_away(world):
    from jobs.run import install_settings
    install_settings(world.store, world.base.with_overrides({"roles": {"admins": ["alice@example.invalid", "mallory@example.invalid"]}}))
    install_settings(world.store, world.base.with_overrides({"roles": {"admins": ["alice@example.invalid"]}}))
    assert setting(world.store, "roles")["admins"] == ["alice@example.invalid"]


def test_retention_removes_redacted_text_too(world):
    from intake.pipeline import retention
    old = util.ago(days=400)
    t = world.store.select("turns_redacted", limit=1)[0]
    world.store.update("turns_redacted", {"turn_id": t["turn_id"]}, {"time": old})
    retention(world.store, world.base)
    assert world.store.get("turns_redacted", t["turn_id"]) is None


def test_split_lists_sort_nulls_the_way_one_statement_does(world):
    ids = [c["case_id"] for c in world.store.select("cases")][:12]
    world.store.update("cases", {"case_id": ids[0]}, {"closed_at": None})
    world.store.update("cases", {"case_id": ids[1]}, {"closed_at": util.iso()})
    one = [c["case_id"] for c in world.store.select("cases", {"case_id": ("in", ids)}, order="closed_at asc, case_id asc")]
    world.store.max_in = 5
    assert [c["case_id"] for c in world.store.select("cases", {"case_id": ("in", ids)}, order="closed_at asc, case_id asc")] == one


# ---- third review -----------------------------------------------------------------------------------------------
def test_numbers_and_named_things_keep_questions_apart(world):
    """Third review, finding 1."""
    assert privacy.key("readmission rate within 30 days in 2023") != privacy.key("readmission rate within 90 days in 2024")
    assert privacy.key("Top 5 providers by claims") != privacy.key("Top 50 providers by claims")
    assert privacy.key("MRN 12345678 visits") == privacy.key("mrn: 12345678 visits") == privacy.key("mrn #12345678 visits")
    from board.cases import open_case
    base = world.store.select("turns", limit=1)[0]
    ids = []
    for n, q in enumerate(["denied claims for Priya Raman", "denied claims for Tom Okafor", "wait time for Magnetic Resonance Imaging appointments",
                           "wait time for Total Knee Replacement appointments"]):
        turn = {**base, "turn_id": f"t-named-{n}", "question": q, "pattern_key": privacy.key(q), "time": util.iso()}
        ids.append(open_case(world.store, turn, "thumbs_down", cfg=world.cfg)[0])
    assert len(set(ids)) == 4


def test_a_lost_lease_is_never_swallowed_on_the_way_up(world, monkeypatch):
    """Third review, finding 2."""
    from core import fixes as fixlib, llm
    from core.platform import LostLease
    world.flags(hosted_models=True)
    p = world.platform

    def gone(*a, **k):
        raise LostLease("w")
    p.complete = gone
    with pytest.raises(LostLease):
        llm.ask(world.store, world.cfg, p, "analyst", None, "analyst", "Say something.", {}, {"note": "str"})
    world.investigate()
    fix = world.store.select("fixes", limit=1)[0]
    world.store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "drafted", "proof": None})
    monkeypatch.setattr(fixlib, "_prove", gone)
    from agents.base import Ctx
    with pytest.raises(LostLease):
        fixlib.prove(Ctx(world.store, world.cfg, p, world.store.get("cases", fix["case_id"])), fix, {})
    assert world.store.get("fixes", fix["fix_id"])["state"] == "proving"       # left exactly as the new owner expects it


def test_a_case_whose_fix_was_rolled_back_gets_a_new_draft_and_does_not_stall(world):
    """Third review, finding 3."""
    _approved(world)
    world.flags(outbound=True)
    p = world.platform
    approvals.release_held(world.store, world.base, p)
    fix = next(f for f in world.store.select("fixes") if f["state"] in approvals.DONE and approvals.type_policy(world.cfg, f["type"]).get("undoable"))
    approvals.rollback(world.store, world.base, p, fix["fix_id"], "approver", "It made answers worse for the claims team.")
    pipeline.review(world.store, world.base, p, fix["case_id"], "reviewer@example.invalid", "confirmed", "The verdict stands; the fix was wrong.")
    for _ in range(2):
        pipeline.run(world.store, world.base, p)
    live = [f for f in world.store.select("fixes", {"case_id": fix["case_id"]}) if f["state"] in ("awaiting_approval", "drafted", "approved") and f["type"] not in ("reply", "follow_up")]
    assert live, "nothing is waiting for anyone and the case is not closed"


def test_the_version_a_worker_records_is_the_one_it_worked_on(world):
    """Third review, finding 4: a change that lands while the worker finishes must look new."""
    world.investigate()
    case = world.store.select("cases", {"state": "prove"}, limit=1)[0]
    queue.enqueue(world.store, "advance", case["case_id"])
    item = queue.claim_one(world.store, world.cfg, "w", queue.work_id("advance", case["case_id"]))
    real = pipeline.STEPS["prove"]

    def prove_then_someone_sends(store, cfg, platform, c):
        out = real(store, cfg, platform, c)
        approvals.nudge(store, c["case_id"])            # another job's release, right after this worker's last read
        return out
    pipeline.STEPS["prove"] = prove_then_someone_sends
    try:
        state, seen = pipeline._handle(world.store, world.cfg, world.platform, item)
    finally:
        pipeline.STEPS["prove"] = real
    now = world.store.get("cases", case["case_id"])
    assert seen != f"{now['state']}@{now['updated_at']}"
    queue.complete(world.store, item, state, seen, 0.0, 0)
    assert world.store.get("work", item["work_id"])["state"] == "queued"


def test_a_candidate_that_trades_right_cases_for_escapes_is_refused(world):
    """Third review, finding 5."""
    world.investigate()
    evals.freeze(world.store, world.cfg)
    items = world.store.select("eval_set")
    now = evals.score(items, *evals.current_setup(world.store, world.cfg))
    real = evals.score

    def traded(its, rules=None, threshold=0.7, review_rules=None):
        m = real(its, rules, threshold, review_rules)
        if threshold == 0.123:                           # the candidate: same totals, but one right case now escapes
            victim = m["right_ids"][0]
            return {**m, "escaped_ids": m["escaped_ids"] + [victim], "right_ids": m["right_ids"][1:] + ["x"]}
        return m
    evals.score = traded
    try:
        out = evals.run(world.store, world.cfg, "trade", subject="proposal", threshold=0.123, save=False)
    finally:
        evals.score = real
    assert not out["passed"] and now["n"] >= evals.MIN_ITEMS


def test_one_relabelled_case_is_a_note_not_a_failure_every_night(world):
    """Third review, finding 6."""
    world.investigate()
    evals.freeze(world.store, world.cfg)
    assert evals.run(world.store, world.cfg, "night 0")["passed"]
    item = next(i for i in world.store.select("eval_set") if i["label"].startswith("ai_wrong"))
    world.store.update("eval_set", {"item_id": item["item_id"]}, {"label": "data_wrong"})
    nights = [evals.run(world.store, world.cfg, f"night {n}") for n in (1, 2, 3)]
    assert all(n["passed"] for n in nights), nights[0]["reasons"]
    assert any("never got right" in r for r in nights[0]["reasons"])


@pytest.mark.parametrize("reply", ['{"TEXT 1": ["zubeida"], "TEXT 2": []}', '{"1": [], "2": [], "3": []}', '{"1": [{"span": "zubeida"}], "2": []}',
                                   '{"1": ["someone who is not in the text"], "2": []}', '{"1": []}', "no"])
def test_the_second_pass_withholds_whatever_it_could_not_check(world, reply):
    """Third review, finding 7."""
    world.flags(hosted_models=True, redaction_model=True)
    p = world.platform
    p.complete = lambda prompt, endpoint=None: reply
    out, stats = privacy.second_pass(["visits for zubeida last month", "net revenue last quarter"], world.cfg, world.store, p)
    assert privacy.WITHHELD in out and "visits for zubeida last month" not in out


def test_a_long_text_is_read_to_its_end(world):
    world.flags(hosted_models=True, redaction_model=True)
    p, seen = world.platform, []

    def model(prompt, endpoint=None):
        import json as _json
        seen.append(prompt)
        n = prompt.count("\nTEXT ")
        return _json.dumps({str(i + 1): (["zubeida"] if "zubeida" in prompt.split("\nTEXT ")[i + 1] else []) for i in range(n)})
    p.complete = model
    long = "net revenue by region " * 200 + "for zubeida"
    out, _ = privacy.second_pass([long], world.cfg, world.store, p)
    assert "zubeida" not in out[0] and out[0] != privacy.WITHHELD


def test_withheld_text_reaches_no_other_column(make_world):
    """Third review, finding 8."""
    from fixtures.generate import SOURCES
    w = make_world()
    w.flags(hosted_models=True, redaction_model=True)
    set_setting(w.store, "sim.model_attack", "the model is down", "test")
    import json as _json
    rows = w.store._run(f"SELECT * FROM {SOURCES['traces']} ORDER BY request_time DESC LIMIT 1", [])
    new = {**rows[0], "trace_id": "tr-withheld", "conversation_id": "cv-withheld", "status": "error",
           "request": _json.dumps({"question": "everything we have on okonkwo adeyemi net revenue last quarter"}),
           "request_time": util.iso(util.now() - timedelta(minutes=2))}
    w.store.append_source(SOURCES["traces"], [new])
    intake.run(w.store, w.base)
    red = w.store.get("turns_redacted", "tr-withheld")
    assert red and red["question"] == privacy.WITHHELD and "okonkwo" not in red["pattern_key"]
    for c in w.store.select("cases"):
        if "tr-withheld" in (c["turn_ids"] or []):
            assert "okonkwo" not in (c["search"] or "") and "okonkwo" not in (c["pattern_key"] or "")
    assert not any("okonkwo" in " ".join(c["tokens"] or []) for c in w.store.select("clusters"))


def test_grouping_tags_are_refused_without_the_salt_outside_the_simulator(monkeypatch):
    """Third review, finding 9."""
    monkeypatch.setattr(privacy, "_salt", None)
    monkeypatch.setenv("ARBITER_MODE", "databricks")
    monkeypatch.setenv("ARBITER_CATALOG", "main")
    monkeypatch.delenv("ARBITER_HASH_SALT", raising=False)
    with pytest.raises(RuntimeError):
        privacy.key("claims for Priya Raman")
    monkeypatch.setattr(privacy, "_salt", None)


# ---- fourth review ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, gone", [("patient Okonkwo Home Health visits", ["Okonkwo"]), ("Dr. Raman Blue Shield visits", ["Raman"]),
                                        ("Mr. Adeyemi Urgent Care bill", ["Adeyemi"]), ("member Zubeida Prior Authorization status", ["Zubeida"]),
                                        ("claims for Priya Raman Blue Shield plan", ["Priya", "Raman"]), ("Okafor Mbeki Primary Care visits", ["Okafor", "Mbeki"])])
def test_a_listed_term_protects_itself_and_not_the_name_beside_it(text, gone):
    out = privacy.redact(text)
    assert not [g for g in gone if g in out], out
    assert any(term in out for term in ("Home Health", "Blue Shield", "Urgent Care", "Prior Authorization", "Primary Care")), out


def test_a_name_at_a_cut_is_still_read_by_the_second_pass(world):
    import json as _json
    world.flags(hosted_models=True, redaction_model=True)
    p = world.platform

    def model(prompt, endpoint=None):
        parts = prompt.split("\nTEXT ")[1:]
        return _json.dumps({str(i + 1): (["zubeida"] if "zubeida" in part else []) for i, part in enumerate(parts)})
    p.complete = model
    text = "x" * (privacy.PIECE - 4) + " zubeida " + "net revenue by region " * 20
    out, stats = privacy.second_pass([text], world.cfg, world.store, p)
    assert "zubeida" not in out[0]


def test_a_second_rollback_is_drafted_again_too(world):
    _approved(world)
    world.flags(outbound=True)
    p = world.platform
    approvals.release_held(world.store, world.base, p)
    first = next(f for f in world.store.select("fixes") if f["state"] in approvals.DONE and approvals.type_policy(world.cfg, f["type"]).get("undoable"))
    case_id = first["case_id"]
    for round_ in (1, 2):
        fix = next(f for f in world.store.select("fixes", {"case_id": case_id}) if f["state"] in approvals.DONE and approvals.type_policy(world.cfg, f["type"]).get("undoable"))
        approvals.rollback(world.store, world.base, p, fix["fix_id"], "approver", "It made answers worse for the claims team.")
        pipeline.review(world.store, world.base, p, case_id, "reviewer@example.invalid", "confirmed", "The verdict stands; the fix was wrong.")
        pipeline.run(world.store, world.base, p)
        waiting = [f for f in world.store.select("fixes", {"case_id": case_id, "state": "awaiting_approval"}) if f["type"] not in ("reply", "follow_up", "recall_notice")]
        assert waiting, f"round {round_}: nothing was drafted again"
        approvals.decide(world.store, world.base, p, waiting[0]["fix_id"], "approver@example.invalid", "approved", "Proof reviewed and the draft is correct.")
        pipeline.run(world.store, world.base, p)


def test_a_case_interrupted_by_the_stop_switch_is_worked_after_it_is_released(world):
    case = world.store.select("cases", {"state": ("in", list(pipeline.STEPS))}, limit=1)[0]
    world.store.update("cases", {"state": ("in", list(pipeline.STEPS)), "case_id": ("!=", case["case_id"])}, {"state": "learn"})
    p, real = world.platform, world.platform.describe

    def stop_during(question):
        controls.set_stop(world.store, True, "admin", "testing the stop switch")
        return real(question)
    p.describe = stop_during
    pipeline.run(world.store, world.base, p)
    p.describe = real
    assert world.store.get("cases", case["case_id"])["state"] in pipeline.STEPS
    controls.set_stop(world.store, False, "admin", "test over")
    pipeline.run(world.store, world.base, p)
    assert world.store.get("cases", case["case_id"])["state"] not in ("open", "enrich", "investigate")
