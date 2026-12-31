"""The state of a table as of a question, on generated Delta histories, against an oracle written another way.

The oracle does not read commits. It keeps the table itself: a list of row batches with the time each arrived, changed by
the same events. What it says about age and freshness is then compared with what the adapter read from the history text.
For a batch whose time cannot be known (a commit of a name nobody listed) it keeps the earliest and the latest possible time.

What differs between two generated histories: the order of 24 kinds of event over 14 days, their row counts and gaps, the
refresh rule, the question's time, and how long the case then waited (0 to 40 days, with daily loads going on meanwhile)."""
import random
from datetime import timedelta

import pytest

from core import util
from core.databricks_platform import operation
from tests.adapter.conftest import DEEP
from tests.adapter.fake_workspace import commit

TABLE = "main.finance.orders"
START = util.parse_ts("2026-11-01T00:00:00Z")
LOADS = [("WRITE", {"mode": "Append"}), ("WRITE", {"mode": "Overwrite"}), ("MERGE", {}), ("CREATE OR REPLACE TABLE AS SELECT", {}), ("COPY INTO", {}), ("STREAMING UPDATE", {})]
QUIET = [("OPTIMIZE", {"auto": "true"}), ("VACUUM END", {}), ("SET TBLPROPERTIES", {}), ("COMPUTE STATS", {}), ("ADD COLUMNS", {}), ("DELETE", {}), ("UPDATE", {}), ("CLUSTER BY", {})]
UNLISTED = ["DLT REFRESH", "WRITE_V2", "PIPELINE WRITE", "REFRESH MATERIALIZED VIEW"]
BREAK = [("DROP COLUMNS", {}), ("RENAME COLUMN", {}), ("REPLACE COLUMNS", {})]


def generate(rng):
    """(commits, refresh rule in hours, the question's time, what is true then)."""
    every = rng.choice([1, 6, 24, 24, 24, 168])
    asked = START + timedelta(days=14, minutes=rng.randrange(1440))
    versions, commits, at, version = {}, [], START, 0
    broke = empty = None
    commits.append(commit(0, util.iso(at)[:19].replace("T", " "), "CREATE TABLE AS SELECT", 100))
    table = versions[0] = (at, at)          # when its newest rows arrived: at the earliest, at the latest
    routine_only = True
    while True:
        at += timedelta(minutes=rng.choice([20, 60, 300, 1440, 1440, 4000]) * rng.uniform(0.6, 1.3))
        if at >= asked:
            break
        version += 1
        r = rng.random()
        if r < 0.45:
            op, more = rng.choice(LOADS)
            rows, table = rng.randint(1, 10 ** 6), (at, at)
        elif r < 0.51:
            op, more, rows, table = rng.choice(UNLISTED), {}, rng.choice([None, 0, 500]), (table[0], at)
        elif r < 0.55:                          # a load that brought nothing: no rows at all, or it only deleted some
            op, more, rows, empty = rng.choice(["WRITE", "MERGE", "MERGE deletes"]), {}, 0, at
        elif r < 0.57:
            op, more, rows, table = "TRUNCATE", {}, None, (None, at)
        elif r < 0.88:
            op, more = rng.choice(QUIET)
            rows = None
        elif r < 0.95:
            (op, more), rows, broke, routine_only = rng.choice(BREAK), None, at, False
        else:
            back = rng.randrange(version)
            op, more, rows, table, broke, routine_only = "RESTORE", {"version": str(back)}, None, versions[back], at, False
        commits.append(commit(version, util.iso(at)[:19].replace("T", " "), op.split(" deletes")[0], rows, **more))
        if "deletes" in op:
            commits[-1]["operationMetrics"]["numTargetRowsDeleted"] = "5000"
        versions[version] = table
    ago = lambda t: (asked - t).total_seconds() / 3600 if t else 10 ** 6  # noqa: E731
    age, due = ago(table[0]) if table[0] == table[1] else None, every * 1.5
    fresh = True if ago(table[0]) <= due else None if ago(table[1]) <= due or ago(empty) <= due else False
    changed = (asked - broke).total_seconds() / 3600 if broke else None
    truth = {"age": age, "fresh": fresh, "changed": changed if changed is not None and changed <= max(48, every * 1.5) else None, "routine": routine_only}
    return commits, every, asked, truth


def later(commits, rng, until):
    """What happens to the table while the case waits: loads as usual, and sometimes a change of columns or a restore."""
    out, version, at = [], commits[-1]["version"], until
    for _ in range(rng.choice([0, 1, 5, 40, 120])):
        version, at = version + 1, at + timedelta(hours=rng.uniform(1, 12))
        op = rng.choice(["WRITE", "WRITE", "WRITE", "OPTIMIZE", "DROP COLUMNS", "DLT REFRESH", "TRUNCATE"])
        out.append(commit(version, util.iso(at)[:19].replace("T", " "), op, 10 if op == "WRITE" else None))
    return out


def test_the_finding_is_right_and_does_not_depend_on_how_long_the_case_waited(adapter, lake):
    """5,000 histories with ARBITER_DEEP=1, 400 by default. Each is looked at twice: at once, and after the wait."""
    rng, wrong, moved, blamed, n, kinds, p, said = random.Random(11), [], [], [], 5000 if DEEP else 400, set(), adapter(), {True: 0, False: 0, None: 0}

    def look(asked):
        p.__dict__.pop("_memory", None)         # another job run: nothing is remembered from the last one
        return p.asset_health(TABLE, util.iso(asked))
    for i in range(n):
        commits, every, asked, truth = generate(rng)
        kinds.add(tuple(c["operation"] for c in commits[-6:]))
        p.cfg = p.cfg.with_overrides({"thresholds": {"expected_refresh_hours": {TABLE: every}}})
        lake.commits[TABLE] = commits
        util.set_now(asked + timedelta(minutes=1))
        now = look(asked)
        lake.commits[TABLE] = commits + later(commits, rng, asked)
        util.set_now(asked + timedelta(days=rng.choice([1, 7, 40])))
        after = look(asked)
        if now != after:
            moved.append((i, now, after))
        said[now.fresh] += 1
        if now.fresh is not truth["fresh"] or (now.fresh is not None and not now.known) or (now.age_hours is None) != (truth["age"] is None) or (truth["age"] is not None and abs(now.age_hours - truth["age"]) > 0.1):
            wrong.append((i, truth, now))
        if (now.changed_hours_before is None) != (truth["changed"] is None) or (truth["changed"] is not None and abs(now.changed_hours_before - truth["changed"]) > 0.02):
            wrong.append((i, truth, now))
        if truth["routine"] and now.changed_hours_before is not None:
            blamed.append((i, now))
    assert not moved and not blamed and not wrong, (len(moved), len(blamed), len(wrong), (moved + blamed + wrong)[:3])
    assert len(kinds) > 0.9 * n, "the histories must differ from one another"
    assert min(said.values()) > 0.05 * n and said[None] < 0.4 * n, f"each answer must be tried, and an unknown must stay the exception: {said}"


def test_operations_are_named_from_the_closed_list():
    for raw, word in (("WRITE", "data_load"), ("MERGE", "data_load"), ("create or replace table as select", "data_load"), ("RESTORE", "restore"), ("OPTIMIZE", "metadata"),
                      ("DROP COLUMNS", "schema_change"), ("ADD COLUMNS", "schema_change"), ("SOMETHING NEW", "unknown"), ("", "unknown"), (None, "unknown")):
        assert operation(raw) == word


def health(adapter, lake, commits, at="2026-11-10T12:00:00Z", every=24):
    lake.commits[TABLE] = commits
    util.set_now(util.parse_ts(at) + timedelta(days=3))
    return adapter({"thresholds": {"expected_refresh_hours": {TABLE: every}}}).asset_health(TABLE, at)


def test_edges_the_generator_does_not_reach(adapter, lake):
    late = "2026-11-10 06:00:00"
    # A busy table: 3,000 small commits after the question. The history is read further back until it covers the question.
    many = [commit(0, "2026-10-01 00:00:00", "CREATE TABLE", None), commit(1, late, "WRITE")] + [commit(i, util.iso(util.parse_ts("2026-11-10T12:00:01Z") + timedelta(seconds=i)), "WRITE") for i in range(2, 3000)]
    h = health(adapter, lake, many)
    assert (h.known, h.fresh, h.age_hours) == (True, True, 6.0)
    # Only maintenance in living memory: stale, by an amount nobody can state.
    h = health(adapter, lake, [commit(0, "2026-10-01 00:00:00", "CREATE TABLE", None)] + [commit(i, f"2026-11-0{i} 00:00:00", "OPTIMIZE", None) for i in range(1, 9)])
    assert (h.known, h.fresh, h.age_hours) == (True, False, None)
    # The load ran on time and brought nothing. Broken upstream, or a quiet day: not known.
    h = health(adapter, lake, [commit(0, "2026-11-01 00:00:00", "WRITE"), commit(1, late, "WRITE", 0)])
    assert (h.known, h.fresh) == (False, None)
    # A history that was cleaned up and starts after the question.
    h = health(adapter, lake, [commit(90, "2026-11-12 00:00:00", "WRITE")])
    assert (h.known, h.fresh, h.changed_hours_before) == (False, None, None)
    # Restored to a version the history no longer holds: its age is not known, and that it was restored is.
    h = health(adapter, lake, [commit(40, "2026-11-09 00:00:00", "WRITE"), commit(41, late, "RESTORE", None, version="3")])
    assert h.fresh is None and h.changed_hours_before == 6.0


def test_a_commit_nobody_can_name_proves_nothing_either_way(adapter, lake):
    """A pipeline that loads each day under a name that is not on the list. "Stale" would be a guess, and so would "fresh"."""
    made = [commit(0, "2026-10-01 00:00:00", "CREATE TABLE", None)]
    for op in ("DLT REFRESH", "REFRESH MATERIALIZED VIEW", "PIPELINE WRITE", "WRITE_V2", ""):
        h = health(adapter, lake, made + [commit(i, f"2026-11-{i:02d} 06:00:00", op) for i in range(1, 11)])
        assert (h.known, h.fresh, h.age_hours) == (False, None, None), op
        p = adapter()
        p.asset_health(TABLE, "2026-11-10T12:00:00Z")
        assert p.gaps() == [{"what": "history", "reason": "malformed"}], "that no name is known must be seen somewhere"
    h = health(adapter, lake, made + [commit(1, "2026-11-10 06:00:00", "WRITE"), commit(2, "2026-11-10 07:00:00", "DLT REFRESH")])
    assert (h.known, h.fresh) == (True, True), "a load within the time allowed is enough"
    h = health(adapter, lake, made + [commit(1, "2026-11-01 06:00:00", "WRITE"), commit(2, "2026-11-05 07:00:00", "DLT REFRESH")])
    assert (h.known, h.fresh, h.age_hours) == (True, False, None), "whatever it was, it came too long ago"


def test_a_delete_brings_nothing_and_an_emptied_table_holds_nothing(adapter, lake):
    old, at = commit(1, "2026-11-01 00:00:00", "WRITE"), "2026-11-10 06:00:00"
    deletes = commit(2, at, "MERGE", 0)
    for deletes["operationMetrics"] in ({"numTargetRowsInserted": "0", "numTargetRowsUpdated": "0", "numTargetRowsDeleted": "5000"}, {"numTargetRowsDeleted": "5000"}):
        h = health(adapter, lake, [old, deletes])
        assert (h.known, h.fresh, h.age_hours) == (False, None, 228.0)
    for op in ("TRUNCATE", "REPLACE TABLE"):
        assert health(adapter, lake, [commit(1, "2026-11-10 00:00:00", "WRITE"), commit(2, at, op, None)]).fresh is None


def test_a_table_replaced_at_each_load_was_not_changed(adapter, lake):
    def daily(*days):
        return [c for i, d in enumerate(days) for c in (commit(2 * i, f"2026-11-{d:02d} 06:00:00", "CREATE OR REPLACE TABLE", None), commit(2 * i + 1, f"2026-11-{d:02d} 06:05:00", "WRITE"))]
    h = health(adapter, lake, daily(8, 9, 10))
    assert (h.known, h.fresh, h.changed_hours_before) == (True, True, None)
    h = health(adapter, lake, daily(10))
    assert (h.fresh, h.changed_hours_before) == (True, 6.0), "replaced once: that may be why the answer is wrong"
    h = health(adapter, lake, daily(8, 9, 10) + [commit(9, "2026-11-10 07:00:00", "DROP COLUMNS", None)])
    assert h.changed_hours_before == 5.0


def test_two_workers_say_the_same_about_one_question(adapter, lake):
    """One read this table's history two minutes before the load that a later question is about."""
    lake.commits[TABLE] = [commit(0, "2026-11-01 00:00:00", "WRITE"), commit(1, "2026-11-08 06:00:00", "WRITE")]
    util.set_now(util.parse_ts("2026-11-10T09:58:00Z"))
    p = adapter({"thresholds": {"expected_refresh_hours": {TABLE: 24}}})
    assert p.asset_health(TABLE, "2026-11-10T09:55:00Z").fresh is False
    lake.commits[TABLE].append(commit(2, "2026-11-10 10:00:00", "WRITE"))
    util.set_now(util.parse_ts("2026-11-10T10:06:00Z"))
    seen = [w.asset_health(TABLE, "2026-11-10T10:05:00Z") for w in (p, type(p)(p.cfg, lake))]
    assert seen[0] == seen[1] and seen[0].fresh is True
    asked = len(lake.asked)
    util.set_now(util.parse_ts("2026-11-10T10:08:00Z"))
    assert p.asset_health(TABLE, "2026-11-10T09:55:00Z").fresh is False and len(lake.asked) == asked, "what was read after the question is used again"


def test_a_view_and_a_refused_read_are_not_healthy_tables(adapter, lake):
    for error, reason in (("[EXPECT_TABLE_NOT_VIEW] is a view", None), ("[INSUFFICIENT_PERMISSIONS] User does not have SELECT", "no_access"), ("[PARSE_SYNTAX_ERROR]", "malformed")):
        lake.errors = {"DESCRIBE HISTORY": RuntimeError(error)}
        p = adapter()
        h = p.asset_health(TABLE, "2026-11-10T12:00:00Z")
        assert (h.known, h.fresh) == (False, None) and p.history(TABLE) is None
        assert p.gaps() == ([{"what": "history", "reason": reason}] if reason else [])
    lake.errors = {"DESCRIBE HISTORY": RuntimeError("Error during request to server: HTTP 503 temporarily unavailable")}
    with pytest.raises(Exception) as e:
        adapter().asset_health(TABLE, "2026-11-10T12:00:00Z")
    assert type(e.value).__name__ == "Unavailable" and e.value.dependency == "warehouse"


def test_a_failed_quality_check_counts_only_near_the_question(adapter, lake):
    lake.create_source("quality", [{"tbl": TABLE, "at": "2026-11-10T01:00:00Z", "result": "failed"}, {"tbl": TABLE, "at": "2026-11-10T13:00:00Z", "result": "passed"}])
    lake.commits[TABLE] = [commit(0, "2026-11-01 00:00:00", "WRITE")]
    p = adapter({"sources": {"table_quality": {"location": "quality", "mapping": {"asset": "tbl", "time": "at", "status": "result"}}}})
    assert [p.asset_health(TABLE, t).quality_ok for t in ("2026-11-10T12:00:00Z", "2026-11-10T14:00:00Z", "2026-11-20T00:00:00Z", "2026-11-05T00:00:00Z")] == [False, True, None, None]
