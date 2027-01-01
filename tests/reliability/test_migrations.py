"""Every earlier shape of the tables reaches the same schema, with its rows. `earlier_schemas.json` holds the tables
and columns of each shape this repository has had, taken from its history."""
import json
from pathlib import Path

import pytest

import migrations
from board.schema import SQLITE_TYPES, TABLES
from core import util
from core.config import Config
from core.store import SqliteStore
from intake.extract import mapped
from intake.signals import conversation_signals
from jobs.run import job

SHAPES = {k: {t: c.split() for t, c in v.items()} for k, v in json.loads((Path(__file__).parent / "earlier_schemas.json").read_text()).items()}


def _older(shape) -> SqliteStore:
    s = SqliteStore(":memory:")
    for table, columns in shape.items():
        known = TABLES.get(table, {"columns": {}})["columns"]
        s._run(f"CREATE TABLE {table} ({', '.join(f'{c} {SQLITE_TYPES[known.get(c, 'str')]}' for c in columns)})", [])
    s._run("INSERT INTO cases (case_id, state, turn_id, turn_ids, reopened, opened_at, updated_at) VALUES ('c1', 'learn', 't1', '[\"t1\"]', 1, '2026-01-01T00:00:00.000Z', '2026-01-05T00:00:00.000Z')", [])
    s._run("INSERT INTO cases (case_id, state, turn_id, turn_ids, reopened, opened_at, updated_at) VALUES ('c2', 'learn', 't2', '[\"t2\"]', 0, '2026-01-01T00:00:00.000Z', '2026-01-05T00:00:00.000Z')", [])
    for i, when in enumerate(("2026-01-02T00:00:00.000Z", "2026-01-03T00:00:00.000Z")):
        s._run("INSERT INTO activity_log (activity_id, time, actor, action, subject, detail) VALUES (?, ?, 'watcher', 'case.reopened', 'c1', '{}')", [f"a{i}", when])
    s._run("INSERT INTO settings (key, value) VALUES ('intake.shares', ?)", [json.dumps({"conv1": ["2026-01-01T10:00:00.000Z", "2026-01-01T11:00:00.000Z"], "conv2": ["2026-01-02T10:00:00.000Z"]})])
    return s


def _shape(store) -> dict:
    return {t: sorted(store._columns(t)) for t in TABLES}


@pytest.mark.parametrize("name", list(SHAPES))
def test_every_earlier_shape_reaches_the_same_schema(name):
    fresh, old = SqliteStore(":memory:"), _older(SHAPES[name])
    cfg = Config.load()
    job("setup", fresh, cfg)
    first = job("setup", old, cfg)
    assert _shape(old) == _shape(fresh) == {t: sorted(v["columns"]) for t, v in TABLES.items()}
    assert first["migrated"] == [n for n, _ in migrations.available()]
    c1, c2 = old.get("cases", "c1"), old.get("cases", "c2")
    assert c1["reopened_at"] == "2026-01-03T00:00:00.000Z" and c2["reopened_at"] is None and c1["turn_ids"] == ["t1"]
    assert {(r["turn_id"], r["at"]) for r in old.select("intake_shares")} == {("conv1", "2026-01-01T10:00:00.000Z"), ("conv1", "2026-01-01T11:00:00.000Z"), ("conv2", "2026-01-02T10:00:00.000Z")}
    assert old.get("settings", "intake.shares") is None
    again = job("setup", old, cfg)
    assert again["migrated"] == [] and again["columns_added"] == [] and old.count("intake_shares") == 3
    assert {r["migration_id"]: r["checksum"] for r in old.select("migrations")} == {r["migration_id"]: r["checksum"] for r in fresh.select("migrations")}


def test_a_setup_that_was_cut_short_is_finished_by_the_next(monkeypatch):
    old = _older(SHAPES[list(SHAPES)[0]])
    old.ensure_schema()
    real = old.insert_absent
    monkeypatch.setattr(old, "insert_absent", lambda table, rows: (_ for _ in ()).throw(ConnectionError()) if table == "migrations" else real(table, rows))
    with pytest.raises(ConnectionError):
        migrations.run(old)
    monkeypatch.undo()
    assert migrations.run(old) == [n for n, _ in migrations.available()]
    assert old.get("cases", "c1")["reopened_at"] and old.count("intake_shares") == 3


@pytest.mark.parametrize("name", list(SHAPES))
def test_an_upgrade_in_two_steps_ends_like_one(name, monkeypatch):
    """The release in between knew only the first migration."""
    old, every = _older(SHAPES[name]), migrations.available()
    for known in range(1, len(every)):
        monkeypatch.setattr(migrations, "available", lambda known=known: every[:known])
        job("setup", old, Config.load())
    monkeypatch.undo()
    job("setup", old, Config.load())
    direct = _older(SHAPES[name])
    job("setup", direct, Config.load())
    assert _shape(old) == _shape(direct)
    for t in ("cases", "intake_shares"):
        assert old.select(t) == direct.select(t)
    assert old.count("migrations") == len(every)


def test_an_applied_migration_may_not_be_edited(store):
    migrations.run(store)
    name = migrations.available()[0][0]
    store.update("migrations", {"migration_id": name}, {"checksum": "0" * 64})
    with pytest.raises(migrations.MigrationError, match=name):
        migrations.run(store)


def test_checks_owed_before_the_upgrade_are_still_run(store):
    """They waited under states that no queue worker looks for, and the count of owed checks left them out."""
    from agents.sentinel import agent as sentinel
    for n, state in enumerate(("owed", "checking", "queued", "leased", "done", "dead")):
        store.insert("work", {"work_id": f"{sentinel.KIND}:b{n}@x", "kind": sentinel.KIND, "subject": f"b{n}@x", "state": state, "priority": 1.0, "attempts": n, "lease_owner": "gone", "created_at": util.iso(), "updated_at": util.iso()})
    store.insert("work", {"work_id": "advance:c1", "kind": "advance", "subject": "c1", "state": "checking", "created_at": util.iso(), "updated_at": util.iso()})
    migrations.run(store)
    assert [w["state"] for w in store.select("work", {"kind": sentinel.KIND}, order="work_id asc")] == ["queued", "queued", "queued", "leased", "done", "dead"]
    assert sentinel.backlog(store)["owed"] == 4 and store.get("work", "advance:c1")["state"] == "checking"
    assert all(w["lease_owner"] is None for w in store.select("work", {"state": "queued"}) if not w["work_id"].endswith("b2@x"))


def test_shares_count_as_before_the_move(world):
    """The signal is read from rows now. Nothing else about it changes."""
    shared = [s["turn_id"] for s in world.store.select("signals", {"share": True})]
    assert world.store.count("intake_shares") == len(world.data["audit"]) and world.store.get("settings", "intake.shares") is None
    events: dict = {}
    for e in (mapped(r, world.cfg.get("sources.audit.mapping")) for r in world.data["audit"]):
        events.setdefault(e["conversation_id"], []).append(util.iso(e["time"]))
    expected = []
    for conv, times in events.items():
        turns = world.store.select("turns", {"conversation_id": conv}, order="time asc")
        expected += [t for t, s in conversation_signals(turns, sorted(times), world.cfg).items() if s["share"]]
    assert sorted(shared) == sorted(expected) and len(shared) > 20
