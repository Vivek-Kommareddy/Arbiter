"""The state of a table as of a question, on generated Delta histories, against an oracle written another way.

The oracle does not read commits. It keeps the table itself: a list of row batches with the time each arrived, changed by
the same events. What it says about age and freshness is then compared with what the adapter read from the history text.

What differs between two generated histories: the order of 13 kinds of event over 14 days, their row counts and gaps, the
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
BREAK = [("DROP COLUMNS", {}), ("RENAME COLUMN", {}), ("REPLACE COLUMNS", {})]


def generate(rng):
    """(commits, refresh rule in hours, the question's time, what is true then)."""
    every = rng.choice([1, 6, 24, 24, 24, 168])
    asked = START + timedelta(days=14, minutes=rng.randrange(1440))
    table, versions, commits, at, version = None, {}, [], START, 0        # `table`: when its newest rows arrived
    broke = None
    commits.append(commit(0, util.iso(at)[:19].replace("T", " "), "CREATE TABLE AS SELECT", 100))
    table = versions[0] = at
    routine_only = True
    while True:
        at += timedelta(minutes=rng.choice([20, 60, 300, 1440, 1440, 4000]) * rng.uniform(0.6, 1.3))
        if at >= asked:
            break
        version += 1
        r = rng.random()
        if r < 0.55:
            op, more = rng.choice(LOADS)
            rows, table = rng.randint(1, 10 ** 6), at
        elif r < 0.88:
            op, more = rng.choice(QUIET)
            rows = None
        elif r < 0.95:
            (op, more), rows, broke, routine_only = rng.choice(BREAK), None, at, False
        else:
            back = rng.randrange(version)
            op, more, rows, table, broke, routine_only = "RESTORE", {"version": str(back)}, None, versions[back], at, False
        commits.append(commit(version, util.iso(at)[:19].replace("T", " "), op, rows, **more))
        versions[version] = table
    age = (asked - table).total_seconds() / 3600
    changed = (asked - broke).total_seconds() / 3600 if broke else None
    truth = {"age": age, "fresh": age <= every * 1.5, "changed": changed if changed is not None and changed <= max(48, every * 1.5) else None, "routine": routine_only}
    return commits, every, asked, truth


def later(commits, rng, until):
    """What happens to the table while the case waits: loads as usual, and sometimes a change of columns or a restore."""
    out, version, at = [], commits[-1]["version"], until
    for _ in range(rng.choice([0, 1, 5, 40, 120])):
        version, at = version + 1, at + timedelta(hours=rng.uniform(1, 12))
        op = rng.choice(["WRITE", "WRITE", "WRITE", "OPTIMIZE", "DROP COLUMNS"])
        out.append(commit(version, util.iso(at)[:19].replace("T", " "), op, 10 if op == "WRITE" else None))
    return out


def test_the_finding_is_right_and_does_not_depend_on_how_long_the_case_waited(adapter, lake):
    """5,000 histories with ARBITER_DEEP=1, 400 by default. Each is looked at twice: at once, and after the wait."""
    rng, wrong, moved, blamed, n, kinds, p = random.Random(11), [], [], [], 5000 if DEEP else 400, set(), adapter()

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
        if not (now.known and now.fresh is truth["fresh"] and abs(now.age_hours - truth["age"]) < 0.1):
            wrong.append((i, truth, now))
        if (now.changed_hours_before is None) != (truth["changed"] is None) or (truth["changed"] is not None and abs(now.changed_hours_before - truth["changed"]) > 0.02):
            wrong.append((i, truth, now))
        if truth["routine"] and now.changed_hours_before is not None:
            blamed.append((i, now))
    assert not moved and not blamed and not wrong, (len(moved), len(blamed), len(wrong), (moved + blamed + wrong)[:3])
    assert len(kinds) > 0.9 * n, "the histories must differ from one another"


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
