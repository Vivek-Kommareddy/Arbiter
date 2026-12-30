"""What the review before sign-off found, each pinned by a test.

Every test here failed, or could not be written, before the fix it names. Two stores on one database file
stand in for two separate jobs: nothing in-process (a lock, a cache) is shared between them.
"""
import os
import threading
from datetime import timedelta

import pytest

from conftest import World
from core import approvals, controls, evals, health, pipeline, privacy, queue, util
from core.config import effective
from core.log import set_setting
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
    assert out == {"failed_queued": 1}
    assert world.store.count("guard_events", {"rule": "crashed"}) == 0
    assert all(not h["strikes"] for h in world.store.select("agent_health"))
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
    assert loose["passed"] == (loose["metrics"]["escaped_rate"] <= same["metrics"]["escaped_rate"])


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
    case = next(c for c in world.store.select("cases") if c["cause"] == "ai_wrong")
    world.store.update("verdicts", {"case_id": case["case_id"]}, {"reviewer": None, "review_outcome": None})
    fix = world.store.select("fixes", {"case_id": case["case_id"]})[0]
    world.store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "confirmed", "type": "ontology_page", "watch_result": {"helped": None}})
    assert learning.truth_for(world.store, case) is None
    world.store.update("fixes", {"fix_id": fix["fix_id"]}, {"watch_result": {"helped": True}})
    assert learning.truth_for(world.store, case)[1] == "fix_confirmed"
